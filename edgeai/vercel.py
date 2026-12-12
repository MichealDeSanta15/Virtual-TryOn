"""The Vercel entrypoint: the same ASGI app, configured for a hosted box.

Vercel's FastAPI preset imports `app` from here (see `[tool.vercel]` in
pyproject.toml). Nothing about the application changes: the catalogue and the
accounts read `DATABASE_URL`, uploads go to the same database instead of a disk,
and the features a serverless function cannot offer — a camera device, a GPU, a
headless browser — are reported as unavailable rather than attempted.

If the deployment is misconfigured (no `EDGEAI_TOKEN`, no `DATABASE_URL`), this
returns a readable 503 naming the missing piece. A blank 500 on a hosted URL is
the least useful thing a server can do.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Sensible hosted defaults. Explicit environment variables always win.
os.environ.setdefault("EDGEAI_DATA", "/tmp/edgeai")
os.environ.setdefault("EDGEAI_LIVE_SEARCH", "off")
os.environ.setdefault("EDGEAI_CAMERA", "off")
# There is no GPU here, so there is nothing to offload around; 'resident' keeps
# the engine's staging bookkeeping out of the way of the refusal message.
os.environ.setdefault("EDGEAI_MEMORY", "resident")

_REASON = None
try:  # pragma: no cover - exercised by the Vercel runtime, not by pytest
    from .server import create_app

    if not os.environ.get("EDGEAI_TOKEN"):
        raise RuntimeError(
            "EDGEAI_TOKEN is not set. Add it in the Vercel project's environment "
            "variables (at least 16 characters)."
        )
    app = create_app()
except Exception as exc:  # pragma: no cover
    _REASON = f"{type(exc).__name__}: {exc}"

    from fastapi import FastAPI
    from fastapi.responses import JSONResponse

    app = FastAPI(title="EdgeAI Try-On (misconfigured)", docs_url=None,
                  redoc_url=None, openapi_url=None)

    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    async def misconfigured(path: str):
        return JSONResponse(
            {"detail": "This deployment is not configured.", "reason": _REASON,
             "fix": "Set EDGEAI_TOKEN and DATABASE_URL, then redeploy. "
                    "See docs/VERCEL.md."},
            status_code=503,
        )


# Some runtimes look for `handler` instead of `app`; both resolve to the same
# ASGI callable, so neither convention can leave the deployment unrouted.
handler = app