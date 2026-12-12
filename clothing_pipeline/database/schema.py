"""Schema for the catalog database.

`SCHEMA_SQL` is the current shape. `MIGRATIONS` upgrades an older database in
place using `PRAGMA user_version`, so a user who already has `products.db` from
the previous release keeps their data instead of losing it.
"""
import logging
import sqlite3
from pathlib import Path

from clothing_pipeline.config import DB_PATH, DB_JOURNAL_MODE

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 4

SCHEMA_SQL = """
-- ── Products table ──────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS products (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source          TEXT NOT NULL,
    source_url      TEXT UNIQUE,
    title           TEXT NOT NULL,
    brand           TEXT,
    price           REAL,
    currency        TEXT DEFAULT 'INR',
    category        TEXT,
    color           TEXT,
    occasion        TEXT,
    sizes           TEXT,
    image_path      TEXT,
    image_url       TEXT,
    metadata        TEXT,
    created_at      DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at      DATETIME DEFAULT CURRENT_TIMESTAMP,
    -- v2: richer filters ────────────────────────────────────────────────
    price_inr       REAL,
    compare_at      REAL,
    discount_pct    REAL,
    available       INTEGER,
    color_family    TEXT,
    pattern         TEXT,
    fabric          TEXT,
    sleeve          TEXT,
    neckline        TEXT,
    fit             TEXT,
    gender          TEXT,
    tryon_quality   REAL,
    quality_label   TEXT,
    image_width     INTEGER,
    image_height    INTEGER
);

-- ── Scrape log ──────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS scrape_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    query           TEXT NOT NULL,
    source          TEXT NOT NULL,
    status          TEXT,
    items_found     INTEGER DEFAULT 0,
    error_message   TEXT,
    duration_ms     INTEGER,
    created_at      DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- ── Cache entries ───────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS cache_entries (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    cache_key       TEXT UNIQUE NOT NULL,
    result_ids      TEXT NOT NULL,
    hit_count       INTEGER DEFAULT 0,
    last_accessed   DATETIME DEFAULT CURRENT_TIMESTAMP,
    created_at      DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- ── Saved looks (v3, owner-scoped since v4) ─────────────────────────────
CREATE TABLE IF NOT EXISTS looks (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    owner           TEXT NOT NULL DEFAULT 'local',
    name            TEXT NOT NULL,
    person_path     TEXT,
    result_path     TEXT,
    garment_path    TEXT,
    product_id      INTEGER,
    category        TEXT,
    preset          TEXT,
    seed            INTEGER,
    metrics         TEXT,
    created_at      DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- ── Favourites (v3, owner-scoped since v4) ──────────────────────────────
-- The unique key is (owner, product_id): two people may like the same piece,
-- and one person liking it twice is still one row.
CREATE TABLE IF NOT EXISTS favourites (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    owner           TEXT NOT NULL DEFAULT 'local',
    product_id      INTEGER NOT NULL,
    note            TEXT,
    created_at      DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(owner, product_id)
);

-- ── Indexes ─────────────────────────────────────────────────────────────
CREATE INDEX IF NOT EXISTS idx_products_brand      ON products(brand);
CREATE INDEX IF NOT EXISTS idx_products_category   ON products(category);
CREATE INDEX IF NOT EXISTS idx_products_price      ON products(price);
CREATE INDEX IF NOT EXISTS idx_products_occasion   ON products(occasion);
CREATE INDEX IF NOT EXISTS idx_products_color      ON products(color);
CREATE INDEX IF NOT EXISTS idx_products_source     ON products(source);
CREATE INDEX IF NOT EXISTS idx_cache_last_accessed ON cache_entries(last_accessed);
CREATE INDEX IF NOT EXISTS idx_scrape_log_query    ON scrape_log(query);
"""

# Postgres carries the v4 shape directly: a hosted deployment starts empty, so
# there is nothing to migrate. Timestamps are TEXT on purpose — the catalogue
# sorts them lexicographically and the UI parses them, and a TEXT column keeps
# that behaviour identical on both engines.
POSTGRES_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS products (
    id              BIGSERIAL PRIMARY KEY,
    source          TEXT NOT NULL,
    source_url      TEXT UNIQUE,
    title           TEXT NOT NULL,
    brand           TEXT,
    price           DOUBLE PRECISION,
    currency        TEXT DEFAULT 'INR',
    category        TEXT,
    color           TEXT,
    occasion        TEXT,
    sizes           TEXT,
    image_path      TEXT,
    image_url       TEXT,
    metadata        TEXT,
    created_at      TEXT DEFAULT (now()::text),
    updated_at      TEXT DEFAULT (now()::text),
    price_inr       DOUBLE PRECISION,
    compare_at      DOUBLE PRECISION,
    discount_pct    DOUBLE PRECISION,
    available       INTEGER,
    color_family    TEXT,
    pattern         TEXT,
    fabric          TEXT,
    sleeve          TEXT,
    neckline        TEXT,
    fit             TEXT,
    gender          TEXT,
    tryon_quality   DOUBLE PRECISION,
    quality_label   TEXT,
    image_width     INTEGER,
    image_height    INTEGER
);

CREATE TABLE IF NOT EXISTS scrape_log (
    id              BIGSERIAL PRIMARY KEY,
    query           TEXT NOT NULL,
    source          TEXT NOT NULL,
    status          TEXT,
    items_found     INTEGER DEFAULT 0,
    error_message   TEXT,
    duration_ms     INTEGER,
    created_at      TEXT DEFAULT (now()::text)
);

CREATE TABLE IF NOT EXISTS cache_entries (
    id              BIGSERIAL PRIMARY KEY,
    cache_key       TEXT UNIQUE NOT NULL,
    result_ids      TEXT NOT NULL,
    hit_count       INTEGER DEFAULT 0,
    last_accessed   TEXT DEFAULT (now()::text),
    created_at      TEXT DEFAULT (now()::text)
);

CREATE TABLE IF NOT EXISTS looks (
    id              BIGSERIAL PRIMARY KEY,
    owner           TEXT NOT NULL DEFAULT 'local',
    name            TEXT NOT NULL,
    person_path     TEXT,
    result_path     TEXT,
    garment_path    TEXT,
    product_id      BIGINT,
    category        TEXT,
    preset          TEXT,
    seed            BIGINT,
    metrics         TEXT,
    created_at      TEXT DEFAULT (now()::text)
);

CREATE TABLE IF NOT EXISTS favourites (
    id              BIGSERIAL PRIMARY KEY,
    owner           TEXT NOT NULL DEFAULT 'local',
    product_id      BIGINT NOT NULL,
    note            TEXT,
    created_at      TEXT DEFAULT (now()::text),
    UNIQUE(owner, product_id)
);

-- Product photography travels with the row on a hosted deployment: a serverless
-- function has no writable disk, and hotlinking a storefront would make the page
-- depend on a third party at runtime.
CREATE TABLE IF NOT EXISTS product_images (
    product_id      BIGINT PRIMARY KEY REFERENCES products(id) ON DELETE CASCADE,
    body            BYTEA NOT NULL,
    content_type    TEXT NOT NULL DEFAULT 'image/png',
    byte_size       INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_products_brand      ON products(brand);
CREATE INDEX IF NOT EXISTS idx_products_category   ON products(category);
CREATE INDEX IF NOT EXISTS idx_products_price      ON products(price);
CREATE INDEX IF NOT EXISTS idx_products_occasion   ON products(occasion);
CREATE INDEX IF NOT EXISTS idx_products_color      ON products(color);
CREATE INDEX IF NOT EXISTS idx_products_source     ON products(source);
CREATE INDEX IF NOT EXISTS idx_cache_last_accessed ON cache_entries(last_accessed);
CREATE INDEX IF NOT EXISTS idx_scrape_log_query    ON scrape_log(query);
CREATE INDEX IF NOT EXISTS idx_looks_owner         ON looks(owner, id);
CREATE INDEX IF NOT EXISTS idx_favourites_owner    ON favourites(owner, product_id);
"""

# v1 -> v2: additive columns for richer filtering.
_V2_COLUMNS = {
    "price_inr": "REAL", "compare_at": "REAL", "discount_pct": "REAL",
    "available": "INTEGER", "color_family": "TEXT", "pattern": "TEXT",
    "fabric": "TEXT", "sleeve": "TEXT", "neckline": "TEXT", "fit": "TEXT",
    "gender": "TEXT", "tryon_quality": "REAL", "quality_label": "TEXT",
    "image_width": "INTEGER", "image_height": "INTEGER",
}

_V2_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_products_price_inr    ON products(price_inr)",
    "CREATE INDEX IF NOT EXISTS idx_products_color_family ON products(color_family)",
    "CREATE INDEX IF NOT EXISTS idx_products_pattern      ON products(pattern)",
    "CREATE INDEX IF NOT EXISTS idx_products_fabric       ON products(fabric)",
    "CREATE INDEX IF NOT EXISTS idx_products_gender       ON products(gender)",
    "CREATE INDEX IF NOT EXISTS idx_products_quality      ON products(tryon_quality)",
    "CREATE INDEX IF NOT EXISTS idx_products_available    ON products(available)",
    "CREATE INDEX IF NOT EXISTS idx_products_title        ON products(title)",
)


def _columns(conn, table="products"):
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _has_table(conn, table):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone() is not None


def _migrate_v4(conn):
    """Give looks and favourites an owner.

    `favourites.product_id` used to be UNIQUE on its own, which cannot simply be
    widened with ALTER TABLE, so the table is rebuilt. Existing rows belong to
    'local' — the operator namespace — which is exactly who created them.
    """
    if _has_table(conn, "looks") and "owner" not in _columns(conn, "looks"):
        conn.execute("ALTER TABLE looks ADD COLUMN owner TEXT NOT NULL DEFAULT 'local'")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_looks_owner ON looks(owner, id)")

    if not _has_table(conn, "favourites"):
        return
    if "owner" in _columns(conn, "favourites"):
        conn.execute("CREATE INDEX IF NOT EXISTS idx_favourites_owner"
                     " ON favourites(owner, product_id)")
        return
    # SQLite ignores a UNIQUE declared inline on the old table once the table is
    # rebuilt, and the DROP/RENAME sequence below removes it for good.
    conn.execute("""
        CREATE TABLE favourites_v4 (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            owner           TEXT NOT NULL DEFAULT 'local',
            product_id      INTEGER NOT NULL,
            note            TEXT,
            created_at      DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(owner, product_id)
        )
    """)
    conn.execute("""
        INSERT INTO favourites_v4 (id, owner, product_id, note, created_at)
        SELECT id, 'local', product_id, note, created_at FROM favourites
    """)
    conn.execute("DROP TABLE favourites")
    conn.execute("ALTER TABLE favourites_v4 RENAME TO favourites")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_favourites_owner"
                 " ON favourites(owner, product_id)")
    logger.info("Favourites rebuilt with an owner column")


def migrate(conn: sqlite3.Connection) -> int:
    """Bring an existing database up to SCHEMA_VERSION. Returns the final version."""
    version = conn.execute("PRAGMA user_version").fetchone()[0] or 0
    if version >= SCHEMA_VERSION:
        return version

    if version < 2:
        existing = _columns(conn)
        for name, kind in _V2_COLUMNS.items():
            if name not in existing:
                conn.execute(f"ALTER TABLE products ADD COLUMN {name} {kind}")
        for statement in _V2_INDEXES:
            conn.execute(statement)
        version = 2
        logger.info("Catalog schema migrated to v2 (rich filters)")

    if version < 3:
        # looks/favourites are CREATE IF NOT EXISTS inside SCHEMA_SQL, which has
        # already run by here; the version bump records the intent.
        version = 3
        logger.info("Catalog schema migrated to v3 (looks, favourites)")

    if version < 4:
        _migrate_v4(conn)
        version = 4
        logger.info("Catalog schema migrated to v4 (per-account ownership)")

    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    conn.commit()
    return SCHEMA_VERSION


def initialize_database(db_path: Path | None = None) -> sqlite3.Connection:
    """Create or upgrade the SQLite database. Safe to call on every startup."""
    path = Path(db_path or DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)

    logger.info("Initializing database at %s", path)

    conn = sqlite3.connect(str(path), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=%s" % DB_JOURNAL_MODE)
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=15000")

    conn.executescript(SCHEMA_SQL)
    migrate(conn)
    conn.commit()

    logger.info("Database initialized successfully")
    return conn


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    """Get a connection to the database (creates/upgrades tables if needed)."""
    return initialize_database(db_path)


def initialize(database) -> None:
    """Create or upgrade whichever engine `database` points at.

    SQLite runs the incremental migrations so an existing `products.db` keeps its
    rows. Postgres is a fresh deployment target by definition, so it gets the
    current v4 shape and no migration history.
    """
    from edgeai.db import Database
    if isinstance(database, Database) and database.is_postgres:
        session = database.connection()
        session.executescript(POSTGRES_SCHEMA_SQL)
        session.commit()
        logger.info("Initialized Postgres catalogue schema (v%s)", SCHEMA_VERSION)
        return
    if isinstance(database, Database):
        session = database.connection()
        try:
            session.raw.executescript(SCHEMA_SQL)
            session.raw.execute("PRAGMA journal_mode=%s" % DB_JOURNAL_MODE)
            migrate(session.raw)
            session.commit()
        finally:
            session.close()
        return
    # A raw sqlite3 connection (tests inject one).
    database.executescript(SCHEMA_SQL)
    migrate(database)
    database.commit()
