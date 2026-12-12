"""The hosted path, against a real Postgres.

Skipped unless `TEST_DATABASE_URL` points at a server the test may wipe. CI runs
it with a `postgres:16` service container, so the Postgres SQL is executed on
every push rather than reviewed and hoped for.

These are the claims a hosted deployment makes:

* the catalogue, accounts, looks, favourites and uploaded images all live in the
  database, so a function with no writable disk still works,
* a product photo comes back from the database, so a page never reaches a
  storefront at runtime,
* and the three things a serverless function cannot do — camera, diffusion, live
  scanning — are refused with a clear 503 instead of a stack trace.
"""
import os
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from clothing_pipeline.database.models import Product
from clothing_pipeline.database.operations import ProductDB

URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not URL, reason="set TEST_DATABASE_URL to run the Postgres tests")

TOKEN = "hosted-test-token-123456"
AUTH = {"Authorization": "Bearer " + TOKEN}


def reset():
    """A blank public schema. Tests own the scratch database."""
    from edgeai.db import Database
    bare = Database(URL)
    with bare.transaction() as session:
        session.executescript("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    bare.close()
    # Fresh ProductDB: dropping the schema removed the tables it created.
    return ProductDB(url=URL)


@pytest.fixture(scope="module")
def catalogue(tmp_path_factory):
    """A published catalogue: rows in Postgres plus their photos."""
    from scripts.publish_catalog import publish

    tmp = tmp_path_factory.mktemp("local")
    source = ProductDB(db_path=tmp / "products.db")
    images = tmp / "images"
    images.mkdir()

    def add(title, category, colour, price, filename):
        path = images / filename
        Image.new("RGB", (300, 400), (180, 150, 120)).save(path)
        return source.insert_product(Product(
            source="test", source_url=f"https://example.com/{filename}",
            title=title, brand="Testbrand", price=price, currency="INR",
            category=category, color=colour, color_family=colour.title(),
            occasion="party", fabric="Linen", pattern="Solid", gender="women",
            tryon_quality=0.8, image_path=str(path),
            metadata={"is_placeholder": False}))

    for index in range(6):
        add(f"Linen shirt number {index}", "shirt", "blue", 1200 + index,
            f"shirt{index}.png")
    add("Silk party dress", "dress", "red", 4500, "dress.png")

    target = reset()
    result = publish(source, target, say=lambda *_: None)
    assert result["published"] == 7, result
    return target


@pytest.fixture(scope="module")
def app(catalogue, tmp_path_factory):
    from edgeai.config import Settings
    from edgeai.server import create_app

    class NoEngine:
        """No weights on a hosted box; the API must refuse, not attempt."""
        available = False
        pipeline = None

    tmp = tmp_path_factory.mktemp("hosted")
    settings = Settings(model_dir=tmp / "models", data_dir=tmp / "data",
                        database_url=URL, blob="postgres")
    app = create_app(settings, TOKEN, NoEngine(), database=catalogue.database)
    with TestClient(app) as client:
        yield client


def search(client, term="linen"):
    job = client.post("/api/catalog/search", headers=AUTH,
                      json={"event": term, "live": False}).json()["id"]
    client.app.state.catalog_worker.pending.join()
    return client.get(f"/api/catalog/search/{job}", headers=AUTH).json()


def test_catalogue_is_read_from_the_database(app):
    report = search(app)
    assert report["state"] == "done", report
    products = report["result"]["products"]
    assert len(products) >= 6
    assert all(p["tryon_supported"] for p in products)
    assert report["result"]["mode"] in ("local_cache", "saved", "cache")


def test_product_photo_comes_from_the_database(app):
    products = search(app)["result"]["products"]
    response = app.get(f"/api/catalog/products/{products[0]['id']}/image", headers=AUTH)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    with Image.open(BytesIO(response.content)) as image:
        assert image.width > 0


def test_selected_garment_is_stored_for_the_caller(app):
    product = search(app)["result"]["products"][0]
    selected = app.post(f"/api/catalog/products/{product['id']}/select", headers=AUTH)
    assert selected.status_code == 200
    asset = selected.json()["garment"]
    # The bytes are in the database, and only the owner can read them back.
    assert app.get(f"/api/assets/{asset}", headers=AUTH).status_code == 200


def test_uploads_survive_without_a_disk(app):
    buffer = BytesIO()
    Image.new("RGB", (80, 120), "white").save(buffer, format="PNG")
    uploaded = app.post("/api/assets", headers=AUTH,
                        files={"file": ("x.png", buffer.getvalue(), "image/png")})
    assert uploaded.status_code == 200
    key = uploaded.json()["id"]
    assert app.get(f"/api/assets/{key}", headers=AUTH).status_code == 200
    assert app.delete("/api/session", headers=AUTH).status_code == 200
    assert app.get(f"/api/assets/{key}", headers=AUTH).status_code == 404


def test_accounts_and_favourites_work_on_postgres(app):
    registered = app.post("/api/auth/register", json={
        "email": "pg@example.com", "password": "correct horse battery"}).json()
    headers = {"Authorization": "Bearer " + registered["token"]}
    assert app.get("/api/auth/me", headers=headers).json()["kind"] == "user"

    product = search(app)["result"]["products"][0]
    assert app.post(f"/api/catalog/products/{product['id']}/favourite",
                    headers=headers).json()["favourite"] is True
    favourites = app.get("/api/catalog/favourites", headers=headers).json()["products"]
    assert [p["id"] for p in favourites] == [product["id"]]

    # Another account starts with nothing, which is the whole point.
    other = app.post("/api/auth/register", json={
        "email": "pg2@example.com", "password": "correct horse battery"}).json()
    others = {"Authorization": "Bearer " + other["token"]}
    assert app.get("/api/catalog/favourites", headers=others).json()["products"] == []

    look = app.post("/api/looks", headers=headers, json={"name": "Wedding guest"})
    assert look.status_code == 201
    assert app.get("/api/looks", headers=headers).json()["looks"][0]["name"] == "Wedding guest"
    assert app.get("/api/looks", headers=others).json()["looks"] == []


def test_what_a_function_cannot_do_is_refused_clearly(app):
    status = app.get("/api/status", headers=AUTH).json()
    assert status["deployment"]["database"] == "postgres"
    assert status["deployment"]["blob"] == "postgres"
    assert status["deployment"]["diffusion"] is False
    assert status["deployment"]["camera"] is False
    assert status["deployment"]["live_search"] is False

    rendered = app.post("/api/jobs", headers=AUTH,
                        json={"person": "0" * 32, "garment": "0" * 32})
    assert rendered.status_code == 503
    assert "weights" in rendered.json()["detail"].lower()

    camera = app.post("/api/camera/open", headers=AUTH, json={"source": "0"})
    assert camera.status_code == 503
    assert "camera" in camera.json()["detail"].lower()


def test_live_search_is_downgraded_not_attempted(app):
    # The request asks for a storefront scan; the response must be marked saved.
    job = app.post("/api/catalog/search", headers=AUTH,
                   json={"event": "linen", "live": True}).json()["id"]
    app.app.state.catalog_worker.pending.join()
    report = app.get(f"/api/catalog/search/{job}", headers=AUTH).json()["result"]
    assert report["mode"] != "live"
    assert report["products"]


def test_publishing_twice_does_not_duplicate(catalogue, tmp_path):
    from scripts.publish_catalog import publish
    source = ProductDB(db_path=tmp_path / "products.db")
    image = tmp_path / "a.png"
    Image.new("RGB", (200, 300), "white").save(image)
    source.insert_product(Product(
        source="test", source_url="https://example.com/dup", title="Dup shirt",
        price=100, currency="INR", category="shirt", image_path=str(image),
        metadata={"is_placeholder": False}))
    before = catalogue.count_products()
    publish(source, catalogue, say=lambda *_: None)
    publish(source, catalogue, say=lambda *_: None)
    assert catalogue.count_products() == before + 1
