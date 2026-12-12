"""Pose inference must stay off the main thread, and the build must prove it.

Running MediaPipe in the render loop pinned the AR mirror to 5 fps regardless of
how cheap the drawing was — measured in a real browser, with a frame callback
that never exceeded 14 ms once inference moved to a worker. That property is
easy to lose in a refactor and invisible to `tsc`, so it is asserted against the
built output here.

The worker must also be a *classic* worker. MediaPipe loads its WASM runtime with
`importScripts`, which module workers refuse, so Vite is configured with
`worker.format: 'iife'`; an ES worker chunk would break the mirror at runtime.
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "edgeai" / "web" / "dist"


def built_assets():
    if not DIST.is_dir():
        pytest.skip("frontend not built (edgeai/web/dist missing)")
    assets = DIST / "assets"
    if not assets.is_dir():
        pytest.skip("frontend assets missing from the build")
    return assets, list(assets.glob("*.js"))


def pose_worker_chunk():
    _, files = built_assets()
    chunks = [p for p in files if p.name.startswith("poseWorker-")]
    assert len(chunks) == 1, f"expected one pose worker chunk, found {[p.name for p in chunks]}"
    return chunks[0]


def test_pose_worker_chunk_exists():
    """Detection was moved into a worker; if the chunk disappears, it regressed."""
    chunk = pose_worker_chunk()
    assert chunk.stat().st_size > 10_000, "the worker should carry the pose runtime"


def test_pose_worker_is_a_classic_script():
    """No import/export: `importScripts` is what MediaPipe needs to load wasm."""
    text = pose_worker_chunk().read_text(encoding="utf-8", errors="replace")
    assert not re.search(r"^\s*(?:import|export)\b", text), \
        "pose worker must be a classic worker (Vite worker.format = 'iife')"
    assert "export{" not in text and "export {" not in text, \
        "an ES module worker would break MediaPipe's importScripts wasm loading"


def test_entry_point_starts_the_worker_without_module_type():
    _, files = built_assets()
    constructions = []
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in re.finditer(r"new Worker\(([^;]{0,400})", text):
            constructions.append((path, match.group(1)))

    assert constructions, "nothing in the bundle constructs a Worker"
    assert any("poseWorker-" in body for _, body in constructions), \
        "the pose worker chunk is built but never instantiated"

    for path, body in constructions:
        assert "type:\"module\"" not in body and "type:'module'" not in body, \
            f"{path.name} constructs a module worker; MediaPipe cannot load wasm there"


def test_worker_uses_local_pose_assets():
    """The worker is where the model and wasm are actually fetched from."""
    text = pose_worker_chunk().read_text(encoding="utf-8", errors="replace")
    assert "/models/pose_landmarker_lite.task" in text, \
        "the worker must load the vendored model, never a CDN copy"
    assert "/wasm" in text, "the worker must load the vendored wasm runtime"
