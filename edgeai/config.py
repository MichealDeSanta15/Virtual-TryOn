from dataclasses import dataclass, field
from pathlib import Path
import os

ROOT = Path(__file__).resolve().parents[1]

# What one account may spend per hour. The operator token is exempt. Diffusion is
# the one that matters: 40 stills an hour already saturates a single GPU.
HOUR_LIMITS = {"render": 40, "prepare": 80, "mask": 120, "upload": 240,
               "search": 30, "credential": 30}

@dataclass(frozen=True)
class Settings:
    model_dir: Path = ROOT / "models"
    data_dir: Path = ROOT / "data"
    width: int = 384
    height: int = 512
    steps: int = 30
    guidance: float = 2.5
    seed: int = 42
    offload: bool = True
    memory_mode: str | None = None
    offline: bool = True
    max_upload_mb: int = 15
    # Denoising solver. DDIM needs 30-50 steps to resolve detail; the higher-order
    # multistep solvers reach the same result in roughly half the steps, which is
    # the difference between a ~30 s and a ~15 s still at 768x1024.
    scheduler: str = "dpmpp"
    # Accounts. The operator token still works; these gate who else may join and
    # how much of the GPU they can take. Zero disables a limit entirely.
    allow_signup: bool = True
    unlimited: tuple = ()
    hourly_limits: dict = field(default_factory=lambda: dict(HOUR_LIMITS), compare=False)
    # Hosted mode. `database_url` moves the catalogue and the accounts onto a
    # network database; `blob` decides where uploaded and rendered images live
    # ('auto' = the database whenever one is configured, else the local disk).
    database_url: str | None = None
    blob: str = "auto"
    # Live storefront scanning needs a real browser, which a hosted function does
    # not have. 'auto' turns it off exactly when a database says "hosted".
    live_search: str = "auto"
    # A hosted function has no camera device either. 'auto' turns the camera
    # routes off exactly when a database says "hosted".
    camera: str = "auto"
    # Google sign-in. Both halves of the client pair are required; without them
    # the endpoint reports that it is unavailable instead of half-working.
    google_client_id: str | None = None
    google_client_secret: str | None = None
    # Must match the redirect URI registered in Google Cloud exactly. Derived
    # from the request when unset, which is right behind a proxy that forwards
    # the original host.
    public_url: str | None = None

    @property
    def effective_memory_mode(self):
        # Retain the direct Python Settings(offload=...) API.
        mode = self.memory_mode or ('sequential' if self.offload else 'resident')
        if mode not in ('staged', 'sequential', 'resident'):
            raise ValueError('EDGEAI_MEMORY must be staged, sequential or resident')
        return mode

    @classmethod
    def from_env(cls):
        mode = os.getenv('EDGEAI_MEMORY')
        if mode is None:
            legacy = os.getenv('EDGEAI_OFFLOAD')
            mode = ('sequential' if legacy == '1' else 'resident') if legacy is not None else 'staged'
        if mode not in ('staged', 'sequential', 'resident'):
            raise ValueError('EDGEAI_MEMORY must be staged, sequential or resident')
        scheduler = (os.getenv('EDGEAI_SCHEDULER') or 'dpmpp').lower()
        if scheduler not in ('dpmpp', 'unipc', 'ddim'):
            raise ValueError('EDGEAI_SCHEDULER must be dpmpp, unipc or ddim')
        # EDGEAI_LIMITS="render=40,search=30" or "off" for a trusted LAN.
        limits = dict(HOUR_LIMITS)
        raw_limits = (os.getenv('EDGEAI_LIMITS') or '').strip()
        if raw_limits:
            if raw_limits.lower() in ('off', 'none', 'unlimited'):
                limits = {}
            else:
                limits = {}
                for part in raw_limits.split(','):
                    if not part.strip():
                        continue
                    name, _, value = part.partition('=')
                    name = name.strip()
                    if name not in HOUR_LIMITS:
                        raise ValueError(f'EDGEAI_LIMITS: unknown action {name!r}')
                    if not value.strip().isdigit():
                        raise ValueError(f'EDGEAI_LIMITS: {name} needs a whole number')
                    limits[name] = int(value)
        allow_signup = (os.getenv('EDGEAI_ALLOW_SIGNUP') or '1').lower() not in ('0', 'false', 'no', 'off')
        database_url = os.getenv('DATABASE_URL') or os.getenv('EDGEAI_DATABASE_URL')
        blob = (os.getenv('EDGEAI_BLOB') or 'auto').lower()
        if blob not in ('auto', 'disk', 'postgres'):
            raise ValueError('EDGEAI_BLOB must be auto, disk or postgres')
        if blob == 'postgres' and not database_url:
            raise ValueError('EDGEAI_BLOB=postgres needs DATABASE_URL')
        live_search = (os.getenv('EDGEAI_LIVE_SEARCH') or 'auto').lower()
        if live_search not in ('auto', 'on', 'off'):
            raise ValueError('EDGEAI_LIVE_SEARCH must be auto, on or off')
        camera = (os.getenv('EDGEAI_CAMERA') or 'auto').lower()
        if camera not in ('auto', 'on', 'off'):
            raise ValueError('EDGEAI_CAMERA must be auto, on or off')
        return cls(model_dir=Path(os.getenv("EDGEAI_MODELS", ROOT / "models")),
                   data_dir=Path(os.getenv("EDGEAI_DATA", ROOT / "data")),
                   offload=mode != "resident", memory_mode=mode, scheduler=scheduler,
                   allow_signup=allow_signup, hourly_limits=limits,
                   database_url=database_url, blob=blob, live_search=live_search,
                   camera=camera,
                   google_client_id=os.getenv('GOOGLE_CLIENT_ID'),
                   google_client_secret=os.getenv('GOOGLE_CLIENT_SECRET'),
                   public_url=(os.getenv('EDGEAI_PUBLIC_URL') or '').rstrip('/') or None)

    @property
    def allows_live_search(self) -> bool:
        if self.live_search == 'on':
            return True
        if self.live_search == 'off':
            return False
        return not self.uses_database

    @property
    def allows_camera(self) -> bool:
        if self.camera == 'on':
            return True
        if self.camera == 'off':
            return False
        return not self.uses_database

    @property
    def uses_database(self) -> bool:
        return bool(self.database_url)

    @property
    def blob_backend(self) -> str:
        if self.blob != 'auto':
            return self.blob
        return 'postgres' if self.uses_database else 'disk'

    def prepare_environment(self):
        # Set before importing transformers / huggingface_hub.
        os.environ.setdefault("HF_HOME", str(self.model_dir / "hub"))
        os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
        if self.offline:
            os.environ["HF_HUB_OFFLINE"] = "1"
            os.environ["TRANSFORMERS_OFFLINE"] = "1"

CATEGORIES = ("upper", "lower", "overall")
# Step counts are paired with the solver, not chosen in isolation. These are
# tuned for the DPM-Solver++ 2M Karras default; with EDGEAI_SCHEDULER=ddim they
# are too few and detail is lost, so raise them if you switch back.
PRESETS = {"draft": (384, 512, 14), "balanced": (512, 768, 18),
           "quality": (768, 1024, 24), "dress": (576, 768, 20)}
