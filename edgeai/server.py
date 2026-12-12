import asyncio
import hmac
import importlib.util
import json
import logging
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import quote, unquote

from fastapi import FastAPI, HTTPException, Request, Depends, UploadFile, File
from fastapi.responses import (FileResponse, HTMLResponse, Response, JSONResponse,
                               RedirectResponse)
from pydantic import BaseModel, Field

from .config import Settings, CATEGORIES, PRESETS
from .accounts import Accounts, AccountError, normalise_email, check_password
from .accounts import MIN_PASSWORD, SESSION_DAYS
from .db import Database
from .limits import RateLimiter, Limited
from .oauth import GoogleOAuth, OAuthError, new_state, pkce_pair
from .engine import TryOnEngine
from .imaging import load_rgb, bgr_to_pil
from .storage import Storage, PostgresStorage, ensure_assets
from .worker import TryOnWorker, BusyError

# cv2, aiortc and the OpenCV camera are only needed by a machine with a camera.
# A hosted function has no device and no aiortc, and importing them there would
# turn a working catalogue into a boot failure, so they are optional.
try:  # pragma: no cover - depends on the deployment image
    import cv2
    _HAS_CV2 = True
except ImportError:  # pragma: no cover
    cv2 = None
    _HAS_CV2 = False

try:  # pragma: no cover
    from .webrtc import WebRTCReceiver
    from .camera import LatestFrame, OpenCVCamera
    _HAS_CAMERA = _HAS_CV2
except ImportError:  # pragma: no cover
    WebRTCReceiver = None
    LatestFrame = OpenCVCamera = None
    _HAS_CAMERA = False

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


CameraOrientation = Literal["source", "portrait_cw", "portrait_ccw", "cw90", "ccw90", "180"]


class CameraRequest(BaseModel):
    source: str = Field(default="0", max_length=512)
    orientation: CameraOrientation | None = None


class CameraOrientationRequest(BaseModel):
    orientation: CameraOrientation


class OfferRequest(BaseModel):
    sdp: str = Field(max_length=100_000)
    type: Literal["offer"]


class RegisterRequest(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)
    name: str | None = Field(default=None, max_length=80)


class LoginRequest(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


class PasswordRequest(BaseModel):
    current: str = Field(max_length=200)
    next: str = Field(max_length=200)


class OAuthExchangeRequest(BaseModel):
    code: str = Field(max_length=200)


def create_app(settings=None, token=None, engine=None, accounts=None, limiter=None,
               database=None):
    settings = settings or Settings.from_env()
    token = token or os.environ.get("EDGEAI_TOKEN")
    if not token or len(token) < 16:
        raise ValueError("Set EDGEAI_TOKEN to a random string of at least 16 characters")
    engine = engine or TryOnEngine(settings)
    # One database descriptor is shared by the catalogue, the accounts and (when
    # configured) the blobs. Locally that is a SQLite file; hosted, a Postgres URL.
    database = database or (Database(settings.database_url) if settings.uses_database
                            else Database(settings.data_dir / "catalog" / "products.db"))
    blob_postgres = settings.blob_backend == "postgres"
    if blob_postgres:
        if not database.is_postgres:
            raise ValueError("EDGEAI_BLOB=postgres needs a Postgres DATABASE_URL")
        ensure_assets(database)
    # The operator's own flat asset directory is kept as-is; accounts get their
    # own root, created on first use.
    store = (PostgresStorage(database, "local", settings.max_upload_mb) if blob_postgres
             else Storage(settings.data_dir / "assets", settings.max_upload_mb))
    if accounts is None:
        # One Postgres database holds both; locally the accounts keep their own
        # file so a catalogue rebuild cannot wipe logins.
        accounts_db = database if database.is_postgres else Database(settings.data_dir / "users.db")
        accounts = Accounts(database=accounts_db)
    limiter = limiter or RateLimiter(settings.hourly_limits)
    stores = {}
    stores_lock = threading.Lock()

    def store_root(principal_id):
        return (settings.data_dir / "assets" if principal_id == "local"
                else settings.data_dir / "users" / principal_id / "assets")

    def store_for(principal_id):
        """One Storage per account, so an asset key is only meaningful inside it."""
        with stores_lock:
            existing = stores.get(principal_id)
            if existing is None:
                existing = (PostgresStorage(database, principal_id, settings.max_upload_mb)
                            if blob_postgres
                            else Storage(store_root(principal_id), settings.max_upload_mb))
                stores[principal_id] = existing
            return existing
    frames = LatestFrame() if _HAS_CAMERA else None
    receiver = WebRTCReceiver(frames) if _HAS_CAMERA else None
    camera = None
    # One camera device, one account at a time. Without this, a second user
    # opening the camera would silently steal the first user's preview.
    camera_owner = None
    worker = None
    catalog_worker = None
    garment_worker = None
    from .catalog import CatalogService
    catalog = CatalogService(settings, store, database=database)
    mask_busy = asyncio.Lock()

    def run_prepare(progress, store, garment, category, mask=None):
        source = store.image(garment)
        selection = store.image(mask).convert('L') if mask else None
        prepared = engine.prepare_garment(source, category, mask=selection, progress=progress)
        return {'garment':store.save(prepared.image), 'mask':store.save(prepared.mask),
                'source':garment, 'category':category, 'metadata':prepared.metadata}

    def run_job(progress, store, **req):
        preparation = req.pop('preparation', None)
        reviewed = req.pop('garment_reviewed', False)
        person = store.image(req.pop("person"))
        garment = store.image(req.pop("garment"))
        mask_key = req.pop("mask", None)
        mask = store.image(mask_key).convert("L") if mask_key else None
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
        app.state.accounts = accounts
        garment_worker = TryOnWorker(run_prepare, history=12)
        app.state.garment_worker = garment_worker
        removed = accounts.purge_expired()
        if removed:
            logging.getLogger(__name__).info("Dropped %s expired sessions", removed)
        yield
        if receiver is not None:
            await receiver.close()
        if camera:
            try:
                await asyncio.to_thread(camera.release)
            except RuntimeError:
                pass
        worker.close()
        catalog_worker.close()
        garment_worker.close()
        if frames is not None:
            frames.release()

    app = FastAPI(title="EdgeAI Try-On • local research prototype", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.frames = frames

    async def authorized(request: Request):
        supplied = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        # Never put a token in a URL, logs, referer or an image src.
        #
        # Two kinds of credential are accepted: the operator token printed in the
        # terminal (this machine's owner, unlimited and scoped to 'local'), and an
        # account session token issued by /api/auth/login. Everything downstream
        # works off `request.state.principal`, never off the raw header.
        if supplied:
            if hmac.compare_digest(supplied, token):
                request.state.principal = {"kind": "operator", "id": "local",
                                           "email": None, "name": "This machine"}
                return
            user = accounts.authenticate(supplied)
            if user is not None:
                request.state.principal = {"kind": "user", "id": user["id"],
                                           "email": user["email"], "name": user["name"],
                                           "google": user.get("google", False)}
                return
        raise HTTPException(401, "Pair this browser using the token printed in your "
                                 "terminal, or sign in with an account")

    auth = [Depends(authorized)]

    def principal(request: Request) -> dict:
        found = getattr(request.state, "principal", None)
        if found is None:  # Only reachable if a route forgot the dependency.
            raise HTTPException(401, "Not authenticated")
        return found

    def mine(request: Request) -> str:
        """The owner key: 'local' for the operator, the account id otherwise."""
        return principal(request)["id"]

    def caller_store(request: Request) -> Storage:
        return store_for(mine(request))

    def spend(request: Request, action: str, cost: float = 1.0) -> None:
        """Charge the caller's hourly budget. The operator is never limited."""
        who = principal(request)
        if who["kind"] == "operator":
            return
        try:
            limiter.check(who["id"], action, cost)
        except Limited as exc:
            raise HTTPException(429, str(exc),
                                headers={"Retry-After": str(exc.retry_after)}) from exc

    def diffusion_ready() -> bool:
        # The engine decides; a test double has no weights and still answers the
        # contract, so the default is "yes".
        return bool(getattr(engine, "available", True))

    def live_search_ready() -> bool:
        # The storefront readers need a real browser. A hosted function has none,
        # so it reads the catalogue that was published to the database instead.
        return settings.allows_live_search and importlib.util.find_spec("playwright") is not None

    def camera_ready() -> bool:
        return _HAS_CAMERA and settings.allows_camera

    def require_camera() -> None:
        if not camera_ready():
            raise HTTPException(503, "This deployment has no camera device. Run the "
                                     "service on the machine with the camera (or the "
                                     "phone rig) to use it.")

    def require_diffusion() -> None:
        if not diffusion_ready():
            raise HTTPException(503, "Diffusion weights or torch are not installed on "
                                     "this deployment, so it cannot render. The Studio "
                                     "reports this instead of faking a result.")

    capabilities = {
        "camera": camera_ready(),
        "diffusion": diffusion_ready(),
        "live_search": live_search_ready(),
        "database": database.dialect,
        "blob": settings.blob_backend,
    }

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

    # ── Accounts ─────────────────────────────────────────────────────────
    # These are the only routes that do not require a bearer token: you cannot
    # present a session token before you have one. They are rate-limited by the
    # 'credential' budget for the caller's address, so a script cannot mint
    # sessions or hammer scrypt in a loop.
    @app.get("/api/auth/config")
    async def auth_config(request: Request):
        """What a signed-out visitor needs to render the right form.

        Deliberately says nothing about any account: only whether sign-up is
        open, how long a password must be, and whether Google sign-in is wired up
        on this deployment.
        """
        return {"signup": settings.allow_signup, "min_password": MIN_PASSWORD,
                "session_days": SESSION_DAYS,
                "google": google_for(request.base_url).configured}

    # ── Google sign-in ───────────────────────────────────────────────────
    # A redirect flow: the browser leaves for accounts.google.com and comes back
    # with a one-time code, which the app swaps for its own session token. No
    # token is ever put in a URL that ends up in a referer or a log.
    def google_for(request_base):
        base = settings.public_url or (str(request_base).rstrip('/') if request_base else '')
        return GoogleOAuth(settings.google_client_id, settings.google_client_secret,
                           f"{base}/api/auth/google/callback" if base else '')

    OAUTH_COOKIE = 'edgeai_oauth'

    def oauth_cookie(request, value, max_age=600):
        secure = (request.url.scheme == 'https'
                  or request.headers.get('x-forwarded-proto', '').split(',')[0].strip() == 'https')
        parts = [f"{OAUTH_COOKIE}={value}", 'Path=/api/auth/google', 'HttpOnly',
                 'SameSite=Lax', f'Max-Age={max_age}']
        if secure:
            parts.append('Secure')
        return '; '.join(parts)

    @app.get("/api/auth/google/start")
    async def google_start(request: Request):
        _throttle_signup(request, 'google')
        client = google_for(request.base_url)
        if not client.configured:
            raise HTTPException(503, "Google sign-in is not configured on this server")
        state = new_state()
        verifier, challenge = pkce_pair()
        response = RedirectResponse(client.authorize_url(state, challenge), status_code=307)
        # The state and verifier never leave the server except as an HttpOnly
        # cookie bound to this path: a callback that does not present the same
        # state is refused, which is what stops a login-CSRF.
        response.headers['set-cookie'] = oauth_cookie(
            request, quote(f"{state}:{verifier}", safe=''))
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.get("/api/auth/google/callback")
    async def google_callback(request: Request):
        base = (settings.public_url or str(request.base_url).rstrip('/'))
        home = base + '/'
        failure = request.query_params.get('error')
        if failure:
            return RedirectResponse(f"{home}?oauth_error=denied", status_code=303)

        raw = request.cookies.get(OAUTH_COOKIE, '')
        try:
            state, _, verifier = unquote(raw).partition(':')
        except Exception:
            state = verifier = ''
        supplied = request.query_params.get('state', '')
        code = request.query_params.get('code', '')
        if not raw or not code or not state or not hmac.compare_digest(state, supplied):
            return RedirectResponse(f"{home}?oauth_error=state", status_code=303)

        client = google_for(request.base_url)
        try:
            token = await asyncio.to_thread(client.exchange_code, code, verifier)
            identity = await asyncio.to_thread(client.identity, token)
            session = await asyncio.to_thread(
                accounts.login_google, identity.subject, identity.email, identity.name,
                identity.email_verified, settings.allow_signup,
                request.headers.get('user-agent', '')[:60])
        except OAuthError:
            return RedirectResponse(f"{home}?oauth_error=google", status_code=303)
        except AccountError:
            return RedirectResponse(f"{home}?oauth_error=account", status_code=303)

        # Hand the finished session to the app through a single-use code, not a
        # token in the URL, and not a cookie the browser would keep sending.
        handoff = await asyncio.to_thread(accounts.issue_login_code, session['user']['id'])
        response = RedirectResponse(f"{home}?oauth={quote(handoff, safe='')}", status_code=303)
        response.headers['set-cookie'] = oauth_cookie(request, '', max_age=0)
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.post("/api/auth/oauth/exchange")
    async def oauth_exchange(req: OAuthExchangeRequest, request: Request):
        """Turn a one-time callback code into the session token the app stores."""
        _throttle_signup(request, 'exchange')
        session = await asyncio.to_thread(
            accounts.redeem_login_code, req.code,
            request.headers.get('user-agent', '')[:60])
        if session is None:
            raise HTTPException(400, "That sign-in link has expired or was already used. "
                                     "Try again.")
        user = session['user']
        await asyncio.to_thread(store_for, user['id'])
        return {"token": session['token'],
                "user": {"id": user['id'], "email": user['email'], "name": user['name'],
                         "google": bool(user.get('google'))}}

    @app.post("/api/auth/register", status_code=201)
    async def register(req: RegisterRequest, request: Request):
        if not settings.allow_signup:
            raise HTTPException(403, "Sign-up is closed on this server. Ask the operator "
                                     "for the pairing token.")
        address = normalise_email(req.email)
        check_password(req.password)
        _throttle_signup(request, address)
        try:
            created = await asyncio.to_thread(
                accounts.register, address, req.password, req.name,
                request.headers.get("user-agent", "")[:60])
        except AccountError as exc:
            raise HTTPException(409, str(exc)) from exc
        user = created["user"]
        await asyncio.to_thread(store_for, user["id"])
        return {"token": created["token"],
                "user": {"id": user["id"], "email": user["email"], "name": user["name"]}}

    @app.post("/api/auth/login")
    async def login(req: LoginRequest, request: Request):
        _throttle_signup(request, (req.email or "").strip().lower())
        try:
            session = await asyncio.to_thread(
                accounts.login, req.email, req.password,
                request.headers.get("user-agent", "")[:60])
        except AccountError as exc:
            raise HTTPException(401, str(exc)) from exc
        user = session["user"]
        return {"token": session["token"],
                "user": {"id": user["id"], "email": user["email"], "name": user["name"]}}

    @app.post("/api/auth/logout", dependencies=auth)
    async def logout(request: Request):
        supplied = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        who = principal(request)
        if who["kind"] == "operator":
            return {"status": "the operator token is configured in the environment"}
        accounts.logout(supplied)
        return {"status": "signed out"}

    @app.get("/api/auth/me", dependencies=auth)
    async def me(request: Request):
        who = principal(request)
        return {"kind": who["kind"], "id": who["id"], "email": who["email"],
                "name": who["name"],
                "limits": None if who["kind"] == "operator" else dict(settings.hourly_limits),
                "remaining": None if who["kind"] == "operator" else {
                    action: limiter.remaining(who["id"], action)
                    for action in settings.hourly_limits}}

    @app.post("/api/auth/password", dependencies=auth)
    async def change_password(req: PasswordRequest, request: Request):
        who = principal(request)
        if who["kind"] == "operator":
            raise HTTPException(400, "The operator token is changed in the environment, "
                                     "not here.")
        try:
            await asyncio.to_thread(accounts.change_password, who["id"], req.current, req.next)
        except AccountError as exc:
            raise HTTPException(400, str(exc)) from exc
        # change_password drops every session, including this one.
        return {"status": "password changed; sign in again"}

    @app.get("/api/auth/sessions", dependencies=auth)
    async def list_sessions(request: Request):
        who = principal(request)
        if who["kind"] == "operator":
            return {"sessions": [], "note": "operator token, not a session"}
        return {"sessions": await asyncio.to_thread(accounts.list_sessions, who["id"])}

    @app.delete("/api/auth/sessions/{session_id}", dependencies=auth)
    async def revoke_session(session_id: str, request: Request):
        who = principal(request)
        if who["kind"] == "operator":
            raise HTTPException(400, "The operator token is not a session")
        if len(session_id) < 8 or len(session_id) > 64:
            raise HTTPException(400, "Invalid session id")
        removed = await asyncio.to_thread(accounts.revoke_session, who["id"], session_id)
        if not removed:
            raise HTTPException(404, "Unknown session")
        return {"status": "signed out"}

    def _throttle_signup(request: Request, address: str) -> None:
        """Bound credential attempts per client address, not per account.

        A wrong-password loop and a sign-up loop both cost the same scrypt work,
        so they share one bucket keyed by address: this is what stops the login
        endpoint from being a free CPU heater.
        """
        host = (request.client.host if request.client else "unknown") or "unknown"
        try:
            limiter.check(f"ip:{host}", "credential", 1.0)
        except Limited as exc:
            raise HTTPException(429, str(exc),
                                headers={"Retry-After": str(exc.retry_after)}) from exc

    @app.get("/api/status", dependencies=auth)
    async def status(request: Request):
        who = principal(request)
        return {"models_present": all((settings.model_dir/p).exists() for p in ("base", "catvton", "parser", "vae")),
                "torch_installed": importlib.util.find_spec("torch") is not None,
                "pipeline_loaded": engine.pipeline is not None,
                "scheduler": getattr(engine, "scheduler_name", None) or (
                    "DDIMScheduler" if getattr(engine, "pipeline", None) is not None else None),
                "channels_last": bool(getattr(engine, "channels_last", False)),
                "presets": {name: {"width": w, "height": h, "steps": s}
                            for name, (w, h, s) in PRESETS.items()},
                "camera": frames.status() if frames is not None else {"active": False, "source": None},
                "offline": settings.offline,
                "offload": settings.effective_memory_mode != "resident",
                "memory_mode": settings.effective_memory_mode, "categories": CATEGORIES,
                "frontend": "vite" if (DIST / "index.html").is_file() else "legacy",
                "accounts": {"signup": settings.allow_signup,
                             "registered": accounts.count()},
                # What this particular deployment can actually do. The UI uses it
                # to disable what is missing instead of offering a button that
                # then fails.
                "deployment": {"hosted": settings.uses_database, **capabilities},
                "identity": {"kind": who["kind"], "email": who["email"], "name": who["name"],
                             "google": bool(who.get("google"))},
                "remaining": None if who["kind"] == "operator" else {
                    action: limiter.remaining(who["id"], action)
                    for action in settings.hourly_limits},
                "version": "0.2.0"}

    @app.post("/api/catalog/search", dependencies=auth, status_code=202)
    async def catalog_search(req: CatalogRequest, request: Request):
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
        spend(request, "search")
        values = req.model_dump()
        live = values.pop('live')
        if live and not live_search_ready():
            # A hosted instance has no browser to read a storefront with. It reads
            # the catalogue that was published into its database instead, and the
            # response is marked saved-only so nothing pretends otherwise.
            live = False
        values['scrape_if_empty'] = live
        # `source` stays for old callers; `sources` is the multi-select path.
        if values.get('source') and not values.get('sources'):
            values['sources'] = [values['source']]
        try:
            return {"id": catalog_worker.submit(owner=mine(request), **values)}
        except BusyError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/api/catalog/search/{job_id}", dependencies=auth)
    async def catalog_search_status(job_id: str, request: Request):
        try: return catalog_worker.get(job_id, owner=mine(request))
        except KeyError: raise HTTPException(404,"Unknown or expired catalog search")

    @app.get("/api/catalog/products/{product_id}/image", dependencies=auth)
    async def product_image(product_id: int):
        def thumbnail():
            from io import BytesIO
            image = catalog.image(product_id)
            image.thumbnail((480,640))
            buffer = BytesIO();image.save(buffer,format="PNG")
            return buffer.getvalue()
        return Response(await asyncio.to_thread(thumbnail), media_type="image/png")

    @app.post("/api/catalog/products/{product_id}/select", dependencies=auth)
    async def select_product(product_id: int, request: Request):
        return await asyncio.to_thread(catalog.select, product_id, caller_store(request))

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
    async def favourite_product(request: Request, product_id: int,
                                req: FavouriteRequest | None = None):
        note = req.note if req else None
        return await asyncio.to_thread(catalog.toggle_favourite, product_id, note,
                                       mine(request))

    @app.get("/api/catalog/favourites", dependencies=auth)
    async def list_favourites(request: Request):
        return {"products": await asyncio.to_thread(catalog.list_favourites, mine(request))}

    @app.get("/api/looks", dependencies=auth)
    async def list_looks(request: Request, limit: int = 100):
        return {"looks": await asyncio.to_thread(
            catalog.list_looks, min(500, max(1, limit)), mine(request))}

    @app.post("/api/looks", dependencies=auth, status_code=201)
    async def save_look(req: LookRequest, request: Request):
        payload = req.model_dump()
        payload['name'] = payload['name'].strip()
        if not payload['name']:
            raise HTTPException(400, "Give the look a name")
        look_id = await asyncio.to_thread(catalog.save_look, owner=mine(request), **payload)
        return {"id": look_id}

    @app.delete("/api/looks/{look_id}", dependencies=auth)
    async def delete_look(look_id: int, request: Request):
        removed = await asyncio.to_thread(catalog.delete_look, look_id, mine(request))
        if not removed:
            raise HTTPException(404, "Unknown look")
        return {"status": "deleted"}

    @app.post("/api/assets", dependencies=auth)
    async def upload(request: Request, file: UploadFile = File(...), mask: bool = False):
        spend(request, "upload")
        own = caller_store(request)
        try:
            data = await file.read(own.max_bytes + 1)
            key = await asyncio.to_thread(own.upload, data, mask)
        finally:
            await file.close()
        return {"id": key}

    @app.get("/api/assets/{key}", dependencies=auth)
    async def asset(key: str, request: Request):
        own = caller_store(request)
        data = await asyncio.to_thread(own.read, key)
        # Generated media must never be cached by a proxy: the key is a capability.
        return Response(data, media_type="image/png")

    def require_asset(store, key):
        """400 for a malformed key, 404 for a real key that is not there."""
        from .storage import validate_key
        validate_key(key)
        if not store.exists(key):
            raise FileNotFoundError("Asset no longer exists")

    @app.post("/api/garments/prepare", dependencies=auth, status_code=202)
    async def prepare_garment(req: GarmentPrepareRequest, request: Request):
        require_diffusion()
        own = caller_store(request)
        require_asset(own, req.garment)
        if req.mask:
            require_asset(own, req.mask)
        spend(request, "prepare")
        try:
            return {"id": garment_worker.submit(owner=mine(request), store=own,
                                                **req.model_dump())}
        except BusyError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/api/garments/prepare/{job_id}", dependencies=auth)
    async def garment_preparation(job_id: str, request: Request):
        try: return garment_worker.get(job_id, owner=mine(request))
        except KeyError: raise HTTPException(404, "Unknown/expired garment preparation")

    @app.post("/api/mask", dependencies=auth)
    async def mask(req: MaskRequest, request: Request):
        require_diffusion()
        own = caller_store(request)
        if mask_busy.locked():
            raise HTTPException(409, "Mask parser is busy")
        async with mask_busy:
            person = own.image(req.person)
            spend(request, "mask")
            try:
                mask, parsing = await asyncio.to_thread(engine.make_mask, person, req.category,
                                                          profile=req.profile, hem_fraction=req.hem_fraction, flare=req.flare, sleeves=req.sleeves)
            except Exception as exc:
                raise HTTPException(422, f"Automatic masking unavailable: {exc}. Paint a manual mask instead.") from exc
            return {"mask": own.save(mask), "parsing": own.save(parsing)}

    @app.post("/api/jobs", dependencies=auth, status_code=202)
    async def submit(req: GenerateRequest, request: Request):
        require_diffusion()
        own = caller_store(request)
        owner = mine(request)
        for key in (req.person, req.garment, req.mask):
            if key:
                require_asset(own, key)
        if req.garment_reviewed and not req.preparation:
            raise HTTPException(400, 'Reviewed references require a preparation ID.')
        if req.preparation:
            try: prepared = garment_worker.get(req.preparation, owner=owner)
            except KeyError: raise HTTPException(409, 'Garment preparation expired. Extract and review again.')
            r = prepared.get('result') or {}
            if prepared['state'] != 'done' or r.get('garment') != req.garment or r.get('category') != req.category:
                raise HTTPException(409, 'Prepared garment/category mismatch. Extract the current reference again.')
            if not req.garment_reviewed:
                raise HTTPException(400, 'Review the garment-only preview before generating.')
        spend(request, "render")
        try:
            return {"id": worker.submit(owner=owner, store=own, **req.model_dump())}
        except BusyError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/api/jobs/{job_id}", dependencies=auth)
    async def job(job_id: str, request: Request):
        try:
            return worker.get(job_id, owner=mine(request))
        except KeyError:
            raise HTTPException(404, "Unknown/expired job")

    @app.delete("/api/jobs/{job_id}", dependencies=auth)
    async def cancel(job_id: str, request: Request):
        try:
            worker.cancel(job_id, owner=mine(request))
            return {"status": "cancellation requested; active CUDA work finishes safely"}
        except KeyError:
            raise HTTPException(404, "Unknown/expired job")

    @app.post("/api/camera/open", dependencies=auth)
    async def camera_open(req: CameraRequest, request: Request):
        require_camera()
        nonlocal camera, camera_owner
        owner = mine(request)
        if camera_owner is not None and camera_owner != owner:
            raise HTTPException(409, "The camera is being used by another account")
        await receiver.close()
        if camera:
            await asyncio.to_thread(camera.release)
        source = int(req.source) if req.source.isdigit() else req.source
        if req.orientation is not None:
            frames.set_orientation(req.orientation)
        camera = OpenCVCamera(source, frames).start()
        camera_owner = owner
        return {"status": "opening"}

    @app.post("/api/camera/orientation", dependencies=auth)
    async def camera_orientation(req: CameraOrientationRequest, request: Request):
        require_camera()
        # Shared by preview and saved capture; never a browser-only CSS transform.
        if camera_owner is not None and camera_owner != mine(request):
            raise HTTPException(409, "The camera is being used by another account")
        frames.set_orientation(req.orientation)
        return frames.status()

    @app.post("/api/camera/offer", dependencies=auth)
    async def offer(req: OfferRequest, request: Request):
        require_camera()
        nonlocal camera, camera_owner
        owner = mine(request)
        if camera_owner is not None and camera_owner != owner:
            raise HTTPException(409, "The camera is being used by another account")
        if camera:
            await asyncio.to_thread(camera.release)
            camera = None
        camera_owner = owner
        return await receiver.offer(req.sdp, req.type)

    @app.post("/api/camera/close", dependencies=auth)
    async def camera_close(request: Request):
        require_camera()
        nonlocal camera, camera_owner
        owner = mine(request)
        if camera_owner is not None and camera_owner != owner:
            raise HTTPException(409, "The camera is being used by another account")
        await receiver.close()
        if camera:
            await asyncio.to_thread(camera.release)
            camera = None
        camera_owner = None
        frames.clear()
        return {"status": "closed"}

    @app.get("/api/camera/frame", dependencies=auth)
    async def camera_frame(request: Request):
        require_camera()
        if camera_owner is not None and camera_owner != mine(request):
            raise HTTPException(409, "The camera is being used by another account")
        ok, frame = frames.read()
        if not ok:
            return Response(status_code=204)
        # Orient first (LatestFrame.read), then bound BOTH portrait/landscape preview.
        # Capture retains the full oriented image, subject to its normal 2048px limit.
        h, w = frame.shape[:2]
        if max(w, h) > 800:
            scale = 800 / max(w, h)
            frame = cv2.resize(frame, (max(1, round(w*scale)), max(1, round(h*scale))))
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 75])
        if not ok:
            raise HTTPException(500, "JPEG encode failed")
        return Response(buf.tobytes(), media_type="image/jpeg")

    @app.post("/api/camera/capture", dependencies=auth)
    async def capture(request: Request):
        require_camera()
        own = caller_store(request)
        owner = mine(request)
        if camera_owner is not None and camera_owner != owner:
            raise HTTPException(409, "The camera is being used by another account")
        ok, frame = frames.read()
        if not ok:
            raise HTTPException(409, "No fresh camera frame. Pair a phone or open a webcam.")
        image = bgr_to_pil(frame)
        image.thumbnail((2048, 2048))
        return {"id": own.save(image), "width": image.width, "height": image.height}

    @app.delete("/api/session", dependencies=auth)
    async def clear_session(request: Request):
        own = caller_store(request)
        owner = mine(request)
        with worker.lock, garment_worker.lock:
            running = [j for jobs in (worker.jobs, garment_worker.jobs)
                       for j in jobs.values()
                       if j.owner == owner and j.finished is None]
            if running or mask_busy.locked():
                raise HTTPException(409, "Wait for jobs/masking to finish before clearing files")
            # Only this principal's files and job records, never another
            # account's. The shared product catalogue is untouched.
            own.clear()
            worker.forget(owner)
            garment_worker.forget(owner)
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