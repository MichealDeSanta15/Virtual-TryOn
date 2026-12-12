"""Function directory entrypoint.

`vercel.json` and `pyproject.toml` both point at `edgeai.vercel:app`, which is the
documented FastAPI layout. This file exists for the other common layout, where a
project routes `/api/*` to a function under `api/`. It is the same object, not a
second application.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from edgeai.vercel import app, handler  # noqa: E402,F401

__all__ = ["app", "handler"]