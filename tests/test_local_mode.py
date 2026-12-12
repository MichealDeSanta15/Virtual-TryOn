"""Local mode must stay exactly what it was: GPU, camera, live scan, files on disk.

The hosted work added a Postgres path and a capability gate. These tests pin the
other side of that switch, because the failure mode nobody would notice until it
mattered is a laptop quietly deciding it is a hosted deployment: no render, no
storefront scan, and photographs written somewhere unexpected.

Nothing here needs a GPU. It needs the *decision* to be right — `edgeai/engine.py`
is still the thing that knows whether this machine can render.
"""
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from edgeai.config import Settings
from edgeai.engine import TryOnResult
from edgeai.server import create_app

TOKEN = "local-mode-token-123456"
AUTH = {"Authorization": "Bearer " + TOKEN}


class RealishEngine:
    """A double that claims a working GPU, as the real engine would here."""
    available = True
    pipeline = None

    def make_mask(self, person, category, **kwargs):
        return Image.new("L", person.size, 255), person

    def generate(self, person, garment, mask, progress, **kwargs):
        progress("generating")
        # A render always produces a mask; the caller may not have supplied one.
        produced = mask or Image.new("L", person.size, 255)
        return TryOnResult(person, produced, person, {"local_mode": True})


def local_settings(tmp_path):
    # No database_url: exactly what `main.py` produces on a laptop.
    return Settings(model_dir=tmp_path / "models", data_dir=tmp_path / "data")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    app = create_app(local_settings(tmp_path), TOKEN, RealishEngine())
    with TestClient(app) as c:
        c.data = tmp_path / "data"
        yield c


def upload(client, image=None):
    buffer = BytesIO()
    (image or Image.new("RGB", (60, 80), "white")).save(buffer, format="PNG")
    response = client.post("/api/assets", headers=AUTH,
                           files={"file": ("x.png", buffer.getvalue(), "image/png")})
    assert response.status_code == 200, response.text
    return response.json()["id"]


def test_status_says_every_local_capability_is_available(client):
    deployment = client.get("/api/status", headers=AUTH).json()["deployment"]
    assert deployment["hosted"] is False
    assert deployment["database"] == "sqlite"
    assert deployment["blob"] == "disk"
    assert deployment["diffusion"] is True
    assert deployment["live_search"] is True
    assert deployment["camera"] is True


def test_a_render_request_is_accepted_not_refused(client):
    person = upload(client)
    garment = upload(client)
    response = client.post("/api/jobs", headers=AUTH,
                           json={"person": person, "garment": garment})
    assert response.status_code == 202, response.text
    client.app.state.worker.pending.join()
    job = client.get(f"/api/jobs/{response.json()['id']}", headers=AUTH).json()
    assert job["state"] == "done"
    assert job["result"]["metrics"] == {"local_mode": True}


def test_live_search_request_is_not_downgraded(client):
    # The endpoint must pass `scrape_if_empty` through untouched when a browser is
    # available locally; the hosted path is what coerces it to False.
    seen = {}

    def fake_search(progress, **request):
        seen.update(request)
        progress({"stage": "done", "partial": None})
        return {"mode": "live", "products": [], "total": 0, "sources": [],
                "notice": "", "facets": {}}

    client.app.state.catalog.pipeline.search_report = fake_search
    response = client.post("/api/catalog/search", headers=AUTH,
                           json={"event": "linen", "live": True})
    assert response.status_code == 202
    client.app.state.catalog_worker.pending.join()
    assert seen["scrape_if_empty"] is True


def test_assets_are_files_under_the_data_directory(client):
    key = upload(client)
    stored = client.data / "assets" / f"{key}.png"
    assert stored.is_file()
    assert client.get(f"/api/assets/{key}", headers=AUTH).status_code == 200


def test_reading_an_asset_matches_the_old_load_rgb_exactly(tmp_path):
    """`Storage.image` must be the `load_rgb` the engine used before.

    An RGBA upload is flattened onto white and an EXIF-rotated photo comes back
    upright. If this drifted, a person photo could reach the model with different
    pixels than it did before the storage backend was introduced.
    """
    from edgeai.imaging import load_rgb
    from edgeai.storage import Storage

    store = Storage(tmp_path / "assets")
    key = store.save(Image.new("RGBA", (10, 12), (0, 0, 0, 0)))
    ours = store.image(key)
    reference = load_rgb(store.path(key))
    assert ours.mode == reference.mode == "RGB"
    assert list(ours.getdata()) == list(reference.getdata())


def test_operator_keeps_the_original_asset_directory(tmp_path, monkeypatch):
    """Accounts moved to per-user directories; the operator's did not move."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    app = create_app(local_settings(tmp_path), TOKEN, RealishEngine())
    with TestClient(app) as client:
        key = upload(client)
        assert (tmp_path / "data" / "assets" / f"{key}.png").is_file()
        assert not (tmp_path / "data" / "users" / "local").exists()