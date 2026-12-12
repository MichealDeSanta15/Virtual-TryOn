"""The v3 -> v4 migration must not lose what people already saved.

Accounts gave looks and favourites an owner. Anyone upgrading has rows created
before owners existed, and those rows belong to the operator ('local'), which is
exactly the person who created them.
"""
import sqlite3

from clothing_pipeline.database import schema as schema_module
from clothing_pipeline.database.operations import ProductDB

V3_SQL = """
CREATE TABLE products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL, source_url TEXT UNIQUE, title TEXT NOT NULL,
    brand TEXT, price REAL, currency TEXT DEFAULT 'INR', category TEXT,
    color TEXT, occasion TEXT, sizes TEXT, image_path TEXT, image_url TEXT,
    metadata TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE looks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL, person_path TEXT, result_path TEXT, garment_path TEXT,
    product_id INTEGER, category TEXT, preset TEXT, seed INTEGER, metrics TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE favourites (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER UNIQUE NOT NULL,
    note TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
INSERT INTO products (source, source_url, title, category)
    VALUES ('test', 'https://example.com/p/1', 'Old shirt', 'shirt');
INSERT INTO looks (name, product_id) VALUES ('Saved before accounts', 1);
INSERT INTO favourites (product_id, note) VALUES (1, 'liked it');
PRAGMA user_version = 3;
"""


def build_v3(path):
    conn = sqlite3.connect(path)
    conn.executescript(V3_SQL)
    conn.commit()
    conn.close()


def test_v3_rows_are_adopted_by_the_operator_and_the_unique_key_widens(tmp_path):
    path = tmp_path / 'products.db'
    build_v3(path)

    # Opening through the normal path runs the whole migration.
    db = ProductDB(db_path=path)

    assert db.list_looks(owner='local')[0]['name'] == 'Saved before accounts'
    assert [p['id'] for p in db.list_favourites('local')] == [1]

    # Two people may now like the same product; the old table only allowed one.
    assert db.toggle_favourite(1, None, 'ada') is True
    assert db.toggle_favourite(1, None, 'bob') is True
    assert {p['id'] for p in db.list_favourites('ada')} == {1}
    assert {p['id'] for p in db.list_favourites('bob')} == {1}
    # And the toggle still removes only the caller's row.
    assert db.toggle_favourite(1, None, 'ada') is False
    assert db.list_favourites('ada') == []
    assert {p['id'] for p in db.list_favourites('local')} == {1}

    version = sqlite3.connect(path).execute("PRAGMA user_version").fetchone()[0]
    assert version == schema_module.SCHEMA_VERSION


def test_migration_is_idempotent(tmp_path):
    path = tmp_path / 'products.db'
    build_v3(path)
    ProductDB(db_path=path)
    ProductDB(db_path=path)
    assert [p['id'] for p in ProductDB(db_path=path).list_favourites('local')] == [1]
