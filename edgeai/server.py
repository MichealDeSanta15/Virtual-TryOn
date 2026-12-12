import asyncio
import hmac
import importlib.util
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import cv2
from fastapi import FastAPI, HTTPException, Request, Depends, UploadFile, File
from fastapi.responses import FileResponse, HTMLResponse, Response, JSONResponse
from pydantic import BaseModel, Field

from .config import Settings, CATEGORIES, PRESETS
from .camera import LatestFrame, OpenCVCamera
from .webrtc import WebRTCReceiver
from .engine import TryOnEngine
from .imaging import load_rgb, bgr_to_pil
from .storage import Storage
from .worker import TryOnWorker, BusyError

WEB = Path(__file__).parent / "web"


class CatalogRequest(BaseModel):
    event: str = Field(default="", max_length=160)
    budget: str = Field(default="", max_length=60)
    brand: str | None = Field(default=None, max_length=80)
    category: str | None = Field(default=None, max_length=40)
    color: str | None = Field(default=None, max_length=40)
    color_family: str | None = Field(default=None, max_length=40)
    pattern: str | None = Field(default=None, max_length=40)
    fabric: str | None = Field(default=None, max_length=40)
    sleeve: str | None = Field(default=None, max_length=40)
    neckline: str | None = Field(default=None, max_length=40)
    fit: str | None = Field(default=None, max_length=40)
    gender: str | None = Field(default=None, max_length=20)
    min_quality: float | None = Field(default=None, ge=0, le=1)
    min_discount: float | None = Field(default=None, ge=0, le=100)
    available_only: bool = False
    sort: Literal["relevance", "price_asc", "price_desc", "newest",
                  "discount", "quality", "brand"] = "relevance"
    offset: int = Field(default=0, ge=0, le=10000)
    display_currency: str = Field(default="INR", max_length=8)
    source: str | None = Field(default=None, max_length=40)
    sources: list[str] | None = None
    live: bool = True
    refresh: bool = False
    limit: int = Field(default=24, ge=1, le=50)


class LookRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    person_path: str | None = None
    result_path: str | None = None
    garment_path: str | None = None
    product_id: int | None = None
    category: str | None = None
    preset: str | None = None
    seed: int | None = None
    metrics: dict | None = None


class FavouriteRequest(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class GarmentPrepareRequest(BaseModel):
    garment: str
    category: Literal["upper", "lower", "overall"] = "upper"
    mask: str | None = None  # original reference-photo geometry, NOT person mask


class GenerateRequest(BaseModel):
    person: str
    garment: str
    preparation: str | None = None
    garment_reviewed: bool = False
    mask: str | None = None
    category: Literal["upper", "lower", "overall"] = "upper"
    preset: Literal["draft", "balanced", "quality", "dress"] = "draft"
    seed: int = Field(default=42, ge=0, lt=2**32)


class MaskRequest(BaseModel):
    person: str
    category: Literal["upper", "lower", "overall"] = "upper"
    profile: Literal["standard", "long_dress"] = "standard"
    hem_fraction: float = Field(default=.92, ge=.5, le=.98)
    flare: float = Field(default=.2, ge=0, le=.6)
    sleeves: bool = False


class CameraRequest(BaseModel):
    source: str = Field(default="0", max_length=512)


class OfferRequest(BaseModel):
    sdp: str = Field(max_length=100_000)
    type: Literal["offer"]


def create_app(settings=None, token=None, engine=None):
    settings = settings or Settings.from_env()
    token = token or os.environ.get("EDGEAI_TOKEN")
    if not token or len(token) < 16:
        raise ValueError("Set EDGEAI_TOKEN to a random string of at least 16 characters")
    engine = engine or TryOnEngine(settings)
    store = Storage(settings.data_dir / "assets", settings.max_upload_mb)
    frames = LatestFrame()
    receiver = WebRTCReceiver(frames)
    camera = None
    worker = None
    catalog_worker = None
    garment_worker = None
    from .catalog import CatalogService
    catalog = CatalogService(settings, store)
    mask_busy = asyncio.Lock()

    def run_prepare(progress, garment, category, mask=None):
        source = load_rgb(store.path(garment))
        selection = load_rgb(store.path(mask)).convert('L') if mask else None
        prepared = engine.prepare_garment(source, category, mask=selection, progress=progress)
        return {'garment':store.save(prepared.image), 'mask':store.save(prepared.mask),
                'source':garment, 'category':category, 'metadata':prepared.metadata}

    def run_job(progress, **req):
        preparation = req.pop('preparation', None)
        reviewed = req.pop('garment_reviewed', False)
        person = load_rgb(store.path(req.pop("person")))
        garment = load_rgb(store.path(req.pop("garment")))
        mask_key = req.pop("mask", None)
        mask = load_rgb(store.path(mask_key)).convert("L") if mask_key else None
        result = engine.generate(person, garment, mask=mask, progress=progress, **req)
        return {"image": store.save(result.image), "mask": store.save(result.mask),
                "raw": store.save(result.raw), "metrics": result.metrics,
                "parsing": store.save(result.parsing) if result.parsing else None,
                "condition": store.save(result.condition) if getattr(result, "condition", None) else None,
                "preparation":preparation, "garment_reviewed":reviewed}

    @asynccontextmanager
    async def lifespan(app):
        nonlocal worker, camera, catalog_worker, garment_worker
        worker = TryOnWorker(run_job)
        app.state.worker = worker
        catalog_worker = TryOnWorker(catalog.search, history=12)
        app.state.catalog_worker = catalog_worker
        app.state.catalog = catalog
        garment_worker = TryOnWorker(run_prepare, history=12)
        app.state.garment_worker = garment_worker
        yield
        await receiver.close()
        if camera:
            try:
                await asyncio.to_thread(camera.release)
            except RuntimeError:
                pass
        worker.close()
        catalog_worker.close()
        garment_worker.close()
        frames.release()

    app = FastAPI(title="EdgeAI Try-On • local research prototype", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.frames = frames

    async def authorized(request: Request):
        supplied = request.headers.get("authorization", "").removeprefix("Bearer ")
        # Never put a token in a URL, logs, referer or an image src.
        if not hmac.compare_digest(supplied, token):
            raise HTTPException(401, "Pair this browser using the token printed in your terminal")

    auth = [Depends(authorized)]

    @app.middleware("http")
    async def security_headers(request, call_next):
        # Streaming endpoints also enforce actual size while reading, not only Content-Length.
        length = request.headers.get("content-length")
        if length and (not length.isdigit() or int(length) > (settings.max_upload_mb + 1)*1024**2):
            return JSONResponse({"detail": "Request too large"}, status_code=413)
        response = await call_next(request)
        # API and generated media must never be cached. Static bundles and the
        # pose model set their own long-lived cache header and keep it.
        if "Cache-Control" not in response.headers:
            response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        # No CORS: use the same-origin UI, or a trusted native client with a bearer token.
        return response

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(FileNotFoundError)
    async def missing(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=404)

    # ── Static assets ────────────────────────────────────────────────────
    # A built Vite bundle (edgeai/web/dist) is served when present. The legacy
    # single-page studio remains available as a fallback so an install without a
    # frontend build still works, instead of returning 404 for every asset.
    DIST = WEB / "dist"
    LEGACY = {"app.js", "garment.js", "style.css", "index.html", "phone.html"}

    def _dist_file(relative: str):
        """Resolve inside dist only. Blocks traversal and symlink escapes."""
        candidate = (DIST / relative).resolve()
        try:
            candidate.relative_to(DIST.resolve())
        except ValueError:
            return None
        return candidate if candidate.is_file() else None

    @app.get("/")
    async def index():
        built = _dist_file("index.html")
        return FileResponse(built if built else WEB / "index.html")

    @app.get("/phone")
    async def phone():
        built = _dist_file("phone.html")
        return FileResponse(built if built else WEB / "phone.html")

    @app.get("/static/{name}")
    async def static(name: str):
        built = _dist_file(name)
        if built:
            return FileResponse(built)
        if name in LEGACY:
            return FileResponse(WEB / name)
        raise HTTPException(404)

    @app.get("/assets/{path:path}")
    async def assets(path: str):
        # Vite emits hashed files under /assets/.
        built = _dist_file(Path("assets") / path)
        if not built:
            raise HTTPException(404)
        media = "application/javascript" if built.suffix == ".js" else (
            "text/css" if built.suffix == ".css" else None)
        return FileResponse(built, media_type=media,
                            headers={"Cache-Control": "public, max-age=31536000, immutable"}
                            if "-" in built.stem else None)

    @app.get("/fonts/{path:path}")
    async def fonts(path: str):
        # Self-hosted UI fonts, emitted by Vite from frontend/public/fonts.
        built = _dist_file(Path("fonts") / path)
        if not built:
            raise HTTPException(404)
        media = {".woff2": "font/woff2", ".css": "text/css"}.get(built.suffix)
        # The woff2 files are content-hashed and can be cached forever.
        # fonts.css has a stable name and must be revalidated, or a font change
        # would never reach a returning visitor.
        caching = ("public, max-age=31536000, immutable" if built.suffix == ".woff2"
                   else "public, max-age=300")
        return FileResponse(built, media_type=media,
                            headers={"Cache-Control": caching})

    @app.get("/models/{name}")
    async def models(name: str):
        # Pose landmarker weights are shipped alongside the app so the browser
        # mirror needs no third-party CDN and works on an offline trusted LAN.
        if not name.endswith(".task") or "/" in name or "\\" in name:
            raise HTTPException(404)
        candidate = (WEB / "models" / name).resolve()
        try:
            candidate.relative_to((WEB / "models").resolve())
        except ValueError:
            raise HTTPException(404)
        if not candidate.is_file():
            raise HTTPException(404, "Pose model not installed")
        return FileResponse(candidate, media_type="application/octet-stream",
                            headers={"Cache-Control": "public, max-age=604800"})

    @app.get("/wasm/{name}")
    async def wasm(name: str):
        # MediaPipe Tasks Vision runtime. Same reasoning as the model above.
        if "/" in name or "\\" in name or not name.endswith((".js", ".wasm")):
            raise HTTPException(404)
        candidate = (WEB / "wasm" / name).resolve()
        try:
            candidate.relative_to((WEB / "wasm").resolve())
        except ValueError:
            raise HTTPException(404)
        if not candidate.is_file():
            raise HTTPException(404, "MediaPipe runtime not installed")
        media = "application/wasm" if name.endswith(".wasm") else "application/javascript"
        return FileResponse(candidate, media_type=media,
                            headers={"Cache-Control": "public, max-age=604800"})

    @app.get("/health")
    async def health():
        return {"service": "edgeai-tryon", "version": "0.2.0", "mode": "real-model-only",
                "frontend": "vite" if (DIST / "index.html").is_file() else "legacy"}

    @app.get("/api/status", dependencies=auth)
    async def status():
        return {"models_present": all((settings.model_dir/p).exists() for p in ("base", "catvton", "parser", "vae")),
                "torch_installed": importlib.util.find_spec("torch") is not None,
                "pipeline_loaded": engine.pipeline is not None,
                "scheduler": getattr(engine, "scheduler_name", None) or (
                    "DDIMScheduler" if getattr(engine, "pipeline", None) is not None else None),
                "channels_last": bool(getattr(engine, "channels_last", False)),
                "presets": {name: {"width": w, "height": h, "steps": s}
                            for name, (w, h, s) in PRESETS.items()},
                "camera": frames.status(), "offline": settings.offline,
                "offload": settings.effective_memory_mode != "resident",
                "memory_mode": settings.effective_memory_mode, "categories": CATEGORIES,
                "frontend": "vite" if (DIST / "index.html").is_file() else "legacy",
                "version": "0.2.0"}

    @app.post("/api/catalog/search", dependencies=auth, status_code=202)
    async def catalog_search(req: CatalogRequest):
        from clothing_pipeline.search.engine import SearchEngine
        from clothing_pipeline.scraper.sources import ALL_SOURCES
        SearchEngine.parse_budget(req.budget)  # Reject invalid filters before starting work.
        if not req.event.strip() and not any((req.category, req.color_family,
                                              req.fabric, req.pattern, req.brand)):
            raise HTTPException(400, "Enter an occasion, garment or at least one filter")
        # Validate the registry here: a 400 beats a 202 whose job then fails.
        for slug in ([req.source] if req.source else (req.sources or [])):
            if slug and slug not in ALL_SOURCES:
                raise HTTPException(400, f"Unknown source: {slug}")
        values = req.model_dump()
        values['scrape_if_empty'] = values.pop('live')
        # `source` stays for old callers; `sources` is the multi-select path.
        if values.get('source') and not values.get('sources'):
            values['sources'] = [values['source']]
        try:
            return {"id": catalog_worker.submit(**values)}
        except BusyError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/api/catalog/search/{job_id}", dependencies=auth)
    async def catalog_search_status(job_id: str):
        try: return catalog_worker.get(job_id)
        except KeyError: raise HTTPException(404,"Unknown or expired catalog search")

    @app.get("/api/catalog/products/{product_id}/image", dependencies=auth)
    async def product_image(product_id: int):
        path = await asyncio.to_thread(catalog.image_path, product_id)
        def thumbnail():
            from io import BytesIO
            image = load_rgb(path)
            image.thumbnail((480,640))
            buffer = BytesIO();image.save(buffer,format="PNG")
            return buffer.getvalue()
        return Response(await asyncio.to_thread(thumbnail), media_type="image/png")

    @app.post("/api/catalog/products/{product_id}/select", dependencies=auth)
    async def select_product(product_id: int):
        return await asyncio.to_thread(catalog.select, product_id)

    @app.get("/api/catalog/meta", dependencies=auth)
    async def catalog_meta():
        """Filter vocabulary, source registry and FX table for the UI."""
        from clothing_pipeline.fx import table, SYMBOLS
        from clothing_pipeline.scraper.sources import source_options
        from clothing_pipeline import attributes as attrs
        return {
            "sources": source_options(),
            "currencies": sorted(SYMBOLS),
            "fx": table(),
            "colors": sorted(attrs.COLOR_FAMILIES),
            "patterns": sorted(attrs.PATTERNS),
            "fabrics": sorted(attrs.FABRICS),
            "sleeves": sorted(attrs.SLEEVES),
            "necklines": sorted({n.title() for n in attrs.NECKLINES}),
            "fits": sorted({f.title() for f in attrs.FIT_WORDS}),
            "genders": ["women", "men", "unisex", "kids"],
            "categories": ["dress", "shirt", "t-shirt", "top", "jeans", "trousers",
                           "skirt", "blazer", "kurta", "saree", "lehenga", "sweater",
                           "hoodie", "shorts", "jacket", "co-ord"],
            "sorts": [{"value": "relevance", "label": "Best match"},
                      {"value": "quality", "label": "Best for try-on"},
                      {"value": "price_asc", "label": "Price: low to high"},
                      {"value": "price_desc", "label": "Price: high to low"},
                      {"value": "discount", "label": "Biggest discount"},
                      {"value": "newest", "label": "Newest observed"},
                      {"value": "brand", "label": "Brand A-Z"}],
        }

    @app.get("/api/catalog/featured", dependencies=auth)
    async def catalog_featured(limit: int = 8):
        """Saved products for the scroll showcase; never triggers a scrape."""
        return {"products": await asyncio.to_thread(catalog.featured, limit)}

    @app.get("/api/catalog/facets", dependencies=auth)
    async def catalog_facets(brand: str | None = None, category: str | None = None,
                             color_family: str | None = None, pattern: str | None = None,
                             fabric: str | None = None, gender: str | None = None,
                             sources: str | None = None):
        chosen = [s for s in (sources or "").split(",") if s]
        args = dict(brand=brand, category=category, color_family=color_family,
                    pattern=pattern, fabric=fabric, gender=gender)
        return await asyncio.to_thread(
            lambda: catalog.pipeline._facets(args, chosen))

    @app.post("/api/catalog/products/{product_id}/favourite", dependencies=auth)
    async def favourite_product(product_id: int, req: FavouriteRequest | None = None):
        note = req.note if req else None
        return await asyncio.to_thread(catalog.toggle_favourite, product_id, note)

    @app.get("/api/catalog/favourites", dependencies=auth)
    async def list_favourites():
        return {"products": await asyncio.to_thread(catalog.list_favourites)}

    @app.get("/api/looks", dependencies=auth)
    async def list_looks(limit: int = 100):
        return {"looks": await asyncio.to_thread(catalog.list_looks, min(500, max(1, limit)))}

    @app.post("/api/looks", dependencies=auth, status_code=201)
    async def save_look(req: LookRequest):
        payload = req.model_dump()
        payload['name'] = payload['name'].strip()
        if not payload['name']:
            raise HTTPException(400, "Give the look a name")
        look_id = await asyncio.to_thread(catalog.save_look, **payload)
        return {"id": look_id}

    @app.delete("/api/looks/{look_id}", dependencies=auth)
    async def delete_look(look_id: int):
        removed = await asyncio.to_thread(catalog.delete_look, look_id)
        if not removed:
            raise HTTPException(404, "Unknown look")
        return {"status": "deleted"}

    @app.post("/api/assets", dependencies=auth)
    async def upload(file: UploadFile = File(...), mask: bool = False):
        try:
            data = await file.read(store.max_bytes + 1)
            key = await asyncio.to_thread(store.upload, data, mask)
        finally:
            await file.close()
        return {"id": key}

    @app.get("/api/assets/{key}", dependencies=auth)
    async def asset(key: str):
        return FileResponse(store.path(key), media_type="image/png")

    @app.post("/api/garments/prepare", dependencies=auth, status_code=202)
    async def prepare_garment(req: GarmentPrepareRequest):
        store.path(req.garment)
        if req.mask: store.path(req.mask)
        try:
            return {"id":garment_worker.submit(**req.model_dump())}
        except BusyError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/api/garments/prepare/{job_id}", dependencies=auth)
    async def garment_preparation(job_id: str):
        try: return garment_worker.get(job_id)
        except KeyError: raise HTTPException(404, "Unknown/expired garment preparation")

    @app.post("/api/mask", dependencies=auth)
    async def mask(req: MaskRequest):
        if mask_busy.locked():
            raise HTTPException(409, "Mask parser is busy")
        async with mask_busy:
            person = load_rgb(store.path(req.person))
            try:
                mask, parsing = await asyncio.to_thread(engine.make_mask, person, req.category,
                                                          profile=req.profile, hem_fraction=req.hem_fraction, flare=req.flare, sleeves=req.sleeves)
            except Exception as exc:
                raise HTTPException(422, f"Automatic masking unavailable: {exc}. Paint a manual mask instead.") from exc
            return {"mask": store.save(mask), "parsing": store.save(parsing)}

    @app.post("/api/jobs", dependencies=auth, status_code=202)
    async def submit(req: GenerateRequest):
        for key in (req.person, req.garment, req.mask):
            if key:
                store.path(key)
        if req.garment_reviewed and not req.preparation:
            raise HTTPException(400, 'Reviewed references require a preparation ID.')
        if req.preparation:
            try: prepared = garment_worker.get(req.preparation)
            except KeyError: raise HTTPException(409, 'Garment preparation expired. Extract and review again.')
            r = prepared.get('result') or {}
            if prepared['state'] != 'done' or r.get('garment') != req.garment or r.get('category') != req.category:
                raise HTTPException(409, 'Prepared garment/category mismatch. Extract the current reference again.')
            if not req.garment_reviewed:
                raise HTTPException(400, 'Review the garment-only preview before generating.')
        try:
            return {"id": worker.submit(**req.model_dump())}
        except BusyError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/api/jobs/{job_id}", dependencies=auth)
    async def job(job_id: str):
        try:
            return worker.get(job_id)
        except KeyError:
            raise HTTPException(404, "Unknown/expired job")

    @app.delete("/api/jobs/{job_id}", dependencies=auth)
    async def cancel(job_id: str):
        try:
            worker.cancel(job_id)
            return {"status": "cancellation requested; active CUDA work finishes safely"}
        except KeyError:
            raise HTTPException(404, "Unknown/expired job")

    @app.post("/api/camera/open", dependencies=auth)
    async def camera_open(req: CameraRequest):
        nonlocal camera
        await receiver.close()
        if camera:
            await asyncio.to_thread(camera.release)
        source = int(req.source) if req.source.isdigit() else req.source
        camera = OpenCVCamera(source, frames).start()
        return {"status": "opening"}

    @app.post("/api/camera/offer", dependencies=auth)
    async def offer(req: OfferRequest):
        nonlocal camera
        if camera:
            await asyncio.to_thread(camera.release)
            camera = None
        return await receiver.offer(req.sdp, req.type)

    @app.post("/api/camera/close", dependencies=auth)
    async def camera_close():
        nonlocal camera
        await receiver.close()
        if camera:
            await asyncio.to_thread(camera.release)
            camera = None
        frames.clear()
        return {"status": "closed"}

    @app.get("/api/camera/frame", dependencies=auth)
    async def camera_frame():
        ok, frame = frames.read()
        if not ok:
            return Response(status_code=204)
        # Small monitor preview; original captured frame is retained separately.
        h, w = frame.shape[:2]
        if w > 800:
            frame = cv2.resize(frame, (800, round(h*800/w)))
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 75])
        if not ok:
            raise HTTPException(500, "JPEG encode failed")
        return Response(buf.tobytes(), media_type="image/jpeg")

    @app.post("/api/camera/capture", dependencies=auth)
    async def capture():
        ok, frame = frames.read()
        if not ok:
            raise HTTPException(409, "No fresh camera frame. Pair a phone or open a webcam.")
        image = bgr_to_pil(frame)
        image.thumbnail((2048, 2048))
        return {"id": store.save(image)}

    @app.delete("/api/session", dependencies=auth)
    async def clear_session():
        with worker.lock, garment_worker.lock:
            if (any(j.finished is None for j in worker.jobs.values()) or
                    any(j.finished is None for j in garment_worker.jobs.values()) or mask_busy.locked()):
                raise HTTPException(409, "Wait for jobs/masking to finish before clearing files")
            store.clear()
            worker.jobs.clear()
            garment_worker.jobs.clear()
            parser = getattr(engine, "parser", None)
            if parser is not None:
                parser.clear_cache()
        return {"status": "All session images deleted"}

    @app.get("/{spa_path:path}")
    async def spa(spa_path: str):
        """Client-side routing fallback: a real file if it exists, else index.html.

        API and health routes are registered earlier, so they always win. This
        only catches unmatched GETs, which is exactly how an SPA expects to behave.
        """
        if spa_path.startswith(("api/", "health", "docs", "openapi")):
            raise HTTPException(404)
        built = _dist_file(spa_path)
        if built:
            return FileResponse(built)
        index = _dist_file("index.html")
        if index:
            return FileResponse(index)
        raise HTTPException(404)

    return app