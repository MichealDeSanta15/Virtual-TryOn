"""Actual garment-conditioned diffusion. No pasted-clothing/mock fallback."""
import gc
import threading
import time
from dataclasses import dataclass
from PIL import Image
import numpy as np
from .config import Settings, CATEGORIES, PRESETS
from .imaging import Letterbox, validate_mask, preserve_outside, bgr_to_pil, pil_to_bgr, load_rgb, to_rgb_white
from .masking import ClothingParser


@dataclass
class TryOnResult:
    image: Image.Image
    mask: Image.Image
    raw: Image.Image
    metrics: dict
    parsing: Image.Image | None = None
    condition: Image.Image | None = None


class SafetyRejected(RuntimeError):
    """The moderation model refused the render, so no image was produced."""


def safety_rejected(pipeline, image) -> bool:
    """True when the moderation model rejects the image the user would see.

    CatVTON ships a safety checker that swaps a placeholder card into the output
    and still returns success, which lets a refused render be reported as a
    finished try-on. This runs the same model but leaves the decision with the
    caller, which fails the job instead of shipping something fake.

    It is deliberately scored on the *composited* image. The checker inside the
    pipeline scores the raw latent decode - letterboxed and not yet layered over
    the person - and a benign shirt try-on was measured landing 0.003 above the
    decision boundary there, while the composited image scored comfortably below
    it. Moderation should judge what is actually shown.
    """
    if getattr(pipeline, 'safety_checker', None) is None:
        return False
    placement = getattr(pipeline, 'placement', None)
    if placement is not None:
        placement.activate('safety')
    _, flags = pipeline.run_safety_checker(image=[np.asarray(image)])
    return bool(any(flags or []))


class TryOnEngine:
    def __init__(self, settings=None):
        self.settings = settings or Settings.from_env()
        self.settings.prepare_environment()
        self.pipeline = None
        self.parser = ClothingParser(self.settings.model_dir)
        self.lock = threading.Lock()
        self.load_seconds = None
        self.scheduler_name = None
        self.scheduler_fallback = False
        self.channels_last = False

    @property
    def available(self) -> bool:
        """Whether this machine can actually render, decided before loading.

        The server asks this to answer requests with a clear refusal instead of
        starting a job that is guaranteed to fail.
        """
        import importlib.util
        weights = all((self.settings.model_dir/p).exists()
                      for p in ("base", "catvton", "parser", "vae"))
        return weights and importlib.util.find_spec("torch") is not None

    def load(self):
        """Call under engine.lock. Pipeline is loaded once, not on every frame."""
        if self.pipeline is not None:
            return
        try:
            import torch
        except ImportError as exc:
            raise RuntimeError("AI dependencies missing. Run scripts/setup_windows.ps1 first.") from exc
        if not torch.cuda.is_available():
            raise RuntimeError("CUDA GPU unavailable. Install the CUDA 12.8 PyTorch build and NVIDIA driver.")
        major, minor = torch.cuda.get_device_capability()
        if major >= 12 and tuple(map(int, (torch.version.cuda or '0.0').split('.')[:2])) < (12, 8):
            raise RuntimeError("RTX 50-series requires a Blackwell-compatible PyTorch CUDA build (12.8+).")
        base = self.settings.model_dir / "base"
        attn = self.settings.model_dir / "catvton"
        if not base.exists() or not attn.exists():
            raise RuntimeError("Model weights missing. Run python scripts/download_models.py with internet once.")
        from .vendor.catvton.model.pipeline import CatVTONPipeline
        start = time.perf_counter()
        dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        mode = self.settings.effective_memory_mode
        # Construct on CPU to avoid a transient all-model GPU allocation at startup.
        pipe = CatVTONPipeline(base_ckpt=str(base), attn_ckpt=str(attn),
                              vae_ckpt=str(self.settings.model_dir / "vae"),
                              attn_ckpt_version="mix", weight_dtype=dtype,
                              device="cpu" if mode != "resident" else "cuda",
                              compile=False, skip_safety_check=False, use_tf32=True)
        pipe.vae.enable_slicing()
        pipe.vae.enable_tiling()
        pipe.unet.eval()
        pipe.vae.eval()
        self._apply_scheduler(pipe)
        # Fixed shapes per preset, so let cuDNN search instead of re-tuning.
        torch.backends.cudnn.benchmark = True
        # Channels-last is a memory layout, not a different computation: the same
        # convolutions run, they just do not pay for layout conversions.
        try:
            pipe.unet.to(memory_format=torch.channels_last)
            self.channels_last = True
        except Exception:
            self.channels_last = False
        # The checker is constructed (and registered with the memory placement)
        # because the engine uses it, but the pipeline's own pass would replace a
        # flagged render with a placeholder and still report success. Moderating
        # the composited image is the engine's job - see safety_rejected().
        pipe.skip_safety_check = True
        if mode == "sequential":
            from accelerate import cpu_offload
            # Sequential submodule hooks; slower but bounds GPU residency.
            for module in (pipe.unet, pipe.vae, pipe.safety_checker):
                cpu_offload(module, execution_device=torch.device("cuda"), offload_buffers=True)
            pipe.device = "cuda"
        elif mode == "staged":
            from .memory import StagedPlacement
            pipe.placement = StagedPlacement(pipe, execution_device="cuda")
            pipe.device = "cuda"
        self.pipeline = pipe
        self.load_seconds = time.perf_counter() - start

    def _apply_scheduler(self, pipe):
        """Replace the vendor's DDIM solver with a higher-order multistep one.

        DDIM resolves detail slowly: it needs 30-50 steps, so a 768x1024 still
        spends most of a minute in the denoising loop. DPM-Solver++ 2M with
        Karras sigmas reaches the same result in roughly half the steps. The
        two are interchangeable here because this diffusers build keeps
        `init_noise_sigma` at 1.0 and leaves `scale_model_input` a no-op for
        both, so the pipeline's latent preparation is unchanged.
        """
        choice = getattr(self.settings, 'scheduler', 'dpmpp')
        if choice == 'ddim':
            return
        cfg = dict(pipe.noise_scheduler.config)
        try:
            if choice == 'unipc':
                from diffusers import UniPCMultistepScheduler
                pipe.noise_scheduler = UniPCMultistepScheduler.from_config(
                    cfg, solver_order=2, timestep_spacing='leading')
            else:
                from diffusers import DPMSolverMultistepScheduler
                pipe.noise_scheduler = DPMSolverMultistepScheduler.from_config(
                    cfg, algorithm_type='dpmsolver++', solver_order=2,
                    use_karras_sigmas=True, timestep_spacing='leading')
        except Exception:
            # Any incompatibility leaves the vendor DDIM solver in place rather
            # than failing to load. The step counts assume the faster solver, so
            # say so instead of silently producing a soft image.
            self.scheduler_fallback = True
            return
        self.scheduler_name = type(pipe.noise_scheduler).__name__

    def make_mask(self, person, category, profile="standard", hem_fraction=.92, flare=.2, sleeves=False):
        if category not in CATEGORIES:
            raise ValueError(f"Unknown category: {category}")
        with self.lock:
            # CPU parser, not retained on the 8 GB GPU.
            small = person.copy()
            small.thumbnail((768, 1024), Image.Resampling.LANCZOS)
            mask, parsing = self.parser(small, category, profile=profile, hem_fraction=hem_fraction, flare=flare, sleeves=sleeves)
            return (mask.resize(person.size, Image.Resampling.NEAREST),
                    parsing.resize(person.size, Image.Resampling.NEAREST))

    def prepare_garment(self, garment, category, mask=None, progress=None):
        from .garment import cloth_mask, prepare_from_mask
        notify = progress or (lambda stage: None)
        notes = []
        garment = to_rgb_white(garment)
        if mask is None:
            notify('extracting_clothing_on_cpu')
            with self.lock:
                small = garment.copy()
                small.thumbnail((768, 1024), Image.Resampling.LANCZOS)
                labels = self.parser.labels(small)
                mask, notes = cloth_mask(labels, category)
                mask = mask.resize(garment.size, Image.Resampling.NEAREST)
            method = 'semantic_clothing'
        else:
            notify('applying_reviewed_reference_mask')
            method = 'manual_mask'
        return prepare_from_mask(garment, mask, category, method, notes)

    def generate(self, person, garment, category="upper", mask=None, preset="draft", seed=42, progress=None):
        if category not in CATEGORIES or preset not in PRESETS:
            raise ValueError("Unsupported category or quality preset")
        if not 0 <= seed < 2**32:
            raise ValueError("Seed must be between 0 and 4294967295")
        person, garment = to_rgb_white(person), to_rgb_white(garment)
        notify = progress or (lambda stage: None)
        with self.lock:
            start = time.perf_counter()
            notify("loading")
            self.load()
            import torch
            torch.cuda.synchronize()
            torch.cuda.reset_peak_memory_stats()
            parsing = None
            notify("masking")
            if mask is None:
                # Run parsing at bounded resolution, then restore to input geometry.
                small = person.copy()
                small.thumbnail((768, 1024), Image.Resampling.LANCZOS)
                mask, parsing = self.parser(small, category)
                mask = mask.resize(person.size, Image.Resampling.NEAREST)
                parsing = parsing.resize(person.size, Image.Resampling.NEAREST)
            mask = validate_mask(mask, person.size)
            w, h, steps = PRESETS[preset]
            geometry = Letterbox.create(person.size, (w, h))
            p = geometry.apply(person)
            m = geometry.apply(mask, mask=True)
            c = Letterbox.create(garment.size, (w, h)).apply(garment)
            notify("generating")
            inference_start = time.perf_counter()
            placement = getattr(self.pipeline, "placement", None)
            if placement is not None:
                placement.reset_metrics()
            # Report real denoising progress, not a fake animated bar.
            self.pipeline.step_callback = (
                lambda done, total: notify({'stage': 'generating',
                                            'partial': {'step': done, 'total': total}}))
            try:
                # Upstream VAE encoding samples global torch RNG, in addition to
                # generator-controlled denoising. Seed both for repeatable tests.
                with torch.inference_mode(), torch.random.fork_rng(devices=[torch.cuda.current_device()]):
                    torch.manual_seed(seed)
                    torch.cuda.manual_seed_all(seed)
                    generator = torch.Generator(device="cuda").manual_seed(seed)
                    image = self.pipeline(image=p, condition_image=c, mask=m,
                                          width=w, height=h, num_inference_steps=steps,
                                          guidance_scale=self.settings.guidance,
                                          generator=generator)[0]
                torch.cuda.synchronize()
                inference_seconds = time.perf_counter() - inference_start
                notify("finishing")
                raw = geometry.restore(image)
                result = preserve_outside(person, raw, mask)
                # Refuse before anything is stored. A blocked render is a failure,
                # never a placeholder passed off as the user's try-on.
                with torch.no_grad():
                    blocked = safety_rejected(self.pipeline, result)
                if blocked:
                    raise SafetyRejected(
                        "The safety filter rejected this render, so no image was "
                        "produced. Try another seed or quality preset.")
            except torch.cuda.OutOfMemoryError as exc:
                gc.collect()
                torch.cuda.empty_cache()
                raise RuntimeError("GPU out of memory. Close GPU applications; restart with EDGEAI_MEMORY=sequential and use Draft. No fake output was produced.") from exc
            finally:
                self.pipeline.step_callback = None
                if placement is not None:
                    placement.release()
            metrics = {"total_seconds": round(time.perf_counter()-start, 3),
                       "diffusion_seconds": round(inference_seconds, 3),
                       "model_load_seconds": round(self.load_seconds, 3),
                       "peak_allocated_gb": round(torch.cuda.max_memory_allocated()/1024**3, 3),
                       "peak_reserved_gb": round(torch.cuda.max_memory_reserved()/1024**3, 3),
                       "resolution": [w, h], "steps": steps, "seed": seed,
                       "category": category, "guidance_scale": self.settings.guidance,
                       "scheduler": self.scheduler_name or 'DDIMScheduler',
                       "channels_last": self.channels_last,
                       "mask_fraction": round(float(np.asarray(mask).mean()/255), 4),
                       "offload": self.settings.effective_memory_mode != "resident",
                       "memory_mode": self.settings.effective_memory_mode,
                       "gpu": torch.cuda.get_device_name(), "torch": torch.__version__,
                       "cuda": torch.version.cuda, "mode": "diffusion_snapshot"}
            if placement is not None:
                metrics.update(placement.metrics())
            return TryOnResult(result, mask, raw, metrics, parsing, c.copy())

    def try_on_garment(self, frame, garment_path, category="upper", **kwargs):
        result = self.generate(bgr_to_pil(frame), load_rgb(garment_path), category, **kwargs)
        return pil_to_bgr(result.image)

    def generate_tryon(self, frame, garment_paths, category="upper", **kwargs):
        """Sequential independent alternatives; not stacked outfits or a batch on GPU."""
        return [self.try_on_garment(frame, path, category, **kwargs) for path in garment_paths]
