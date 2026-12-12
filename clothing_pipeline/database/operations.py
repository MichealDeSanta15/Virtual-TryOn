"""
CRUD operations for the products database.
"""

import sqlite3
import json
import logging
from typing import List, Optional, Dict, Any
from datetime import datetime
from pathlib import Path

from clothing_pipeline.database.models import Product, ScrapeLog
from clothing_pipeline.database.schema import get_connection
from clothing_pipeline.config import DB_PATH

logger = logging.getLogger(__name__)


class ProductDB:
    """
    Database access layer for clothing products.

    Thread-safe: each method opens and closes its own connection,
    or you can inject one via the constructor for batch operations.
    """

    def __init__(self, conn=None, db_path=None, url=None, database=None):
        from edgeai.db import Database
        from clothing_pipeline.database.schema import initialize
        self._conn = conn
        self._owns_conn = conn is None
        self._db = None
        if conn is not None:
            self.db_path = Path(db_path or DB_PATH)
            return
        # `db_path` may be a file, a sqlite:// URL or a postgresql:// URL.
        self._db = database or Database(url or db_path or DB_PATH)
        self.db_path = None if self._db.is_postgres else Path(self._db.dsn)
        initialize(self._db)

    @property
    def is_postgres(self) -> bool:
        return bool(self._db is not None and self._db.is_postgres)

    @property
    def database(self):
        """The adapter, for callers that need engine-specific tables."""
        return self._db

    def _get_conn(self):
        if self._conn is not None:
            return self._conn
        return self._db.connection()

    def _close_if_owned(self, conn):
        # A Postgres session is kept per thread; closing it after every query
        # would pay for a new connection on the next one.
        if self._db is not None and self._db.persistent:
            return
        if self._owns_conn and conn is not self._conn:
            conn.close()

    # ── Insert / Upsert ──────────────────────────────────────────────────

    _COLUMNS = (
        "source", "source_url", "title", "brand", "price", "currency",
        "category", "color", "occasion", "sizes", "image_path", "image_url",
        "metadata", "price_inr", "compare_at", "discount_pct", "available",
        "color_family", "pattern", "fabric", "sleeve", "neckline", "fit",
        "gender", "tryon_quality", "quality_label", "image_width", "image_height",
    )

    def _now(self) -> str:
        """The connection's own "now" expression, safe to interpolate."""
        return self._db.now_sql if self._db is not None else "CURRENT_TIMESTAMP"

    @classmethod
    def _upsert_sql_columns(cls):
        columns = cls._COLUMNS
        insert_cols = ",\n                         ".join(columns)
        values = ",\n                         ".join(":" + c for c in columns)
        updates = ",\n                    ".join(
            f"{c} = excluded.{c}" for c in columns
            if c not in ("source_url", "image_path"))
        return insert_cols, values, updates

    def _upsert_sql(self) -> str:
        insert_cols, values, updates = self._upsert_sql_columns()
        return (
            f"INSERT INTO products\n                        ({insert_cols})\n"
            f"                    VALUES\n                        ({values})\n"
            f"                    ON CONFLICT(source_url) DO UPDATE SET\n"
            f"                    {updates},\n"
            f"                    image_path = COALESCE(excluded.image_path, products.image_path),\n"
            f"                    updated_at = {self._now()}"
        )

    def insert_product(self, product: Product) -> int:
        """
        Insert a product. If source_url already exists, update instead.
        Returns the product ID.
        """
        conn = self._get_conn()
        try:
            if not product.source_url or not product.title:
                raise ValueError("Product needs a unique source_url and title")
            conn.execute(self._upsert_sql(), product.to_db_row())
            conn.commit()
            return conn.execute("SELECT id FROM products WHERE source_url=?", (product.source_url,)).fetchone()[0]
        finally:
            self._close_if_owned(conn)

    def bulk_insert(self, products: List[Product]) -> List[int]:
        """Insert multiple products in a single transaction."""
        conn = self._get_conn()
        try:
            statement = self._upsert_sql()
            ids = []
            for product in products:
                if not product.source_url or not product.title:
                    raise ValueError("Product needs a unique source_url and title")
                conn.execute(statement, product.to_db_row())
                ids.append(conn.execute("SELECT id FROM products WHERE source_url=?", (product.source_url,)).fetchone()[0])
            conn.commit()
            return ids
        finally:
            self._close_if_owned(conn)

    # ── Queries ──────────────────────────────────────────────────────────

    def get_product_by_id(self, product_id: int) -> Optional[Product]:
        """Fetch a single product by ID."""
        conn = self._get_conn()
        try:
            row = conn.execute(
                "SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
            return Product.from_db_row(dict(row)) if row else None
        finally:
            self._close_if_owned(conn)

    # Whitelisted sort expressions. A user string is NEVER interpolated into SQL.
    _SORTS = {
        "relevance": "COALESCE(tryon_quality, 0) DESC, price_inr IS NULL, price_inr ASC",
        "price_asc": "price_inr IS NULL, price_inr ASC, id DESC",
        "price_desc": "price_inr IS NULL, price_inr DESC, id DESC",
        "newest": "updated_at DESC, id DESC",
        "discount": "discount_pct IS NULL, discount_pct DESC, id DESC",
        "quality": "COALESCE(tryon_quality, 0) DESC, id DESC",
        "brand": "brand IS NULL, brand ASC, id DESC",
    }

    @classmethod
    def sort_expression(cls, sort: str | None) -> str:
        return cls._SORTS.get((sort or "relevance").casefold(), cls._SORTS["relevance"])

    def _build_filters(
        self,
        *,
        query=None, min_price=None, max_price=None, brand=None, brands=None,
        category=None, categories=None, occasion=None, color=None,
        color_family=None, colors=None, pattern=None, fabric=None,
        sleeve=None, neckline=None, fit=None, gender=None, source=None,
        sources=None, min_quality=None, min_discount=None, available_only=False,
        max_price_inr=None, min_price_inr=None,
    ) -> tuple[str, List[Any]]:
        """Shared WHERE builder used by both search and count so they can never disagree."""
        conditions: List[str] = []
        params: List[Any] = []

        def add_multi(column, value, values):
            # Single value or a list, both return the same semantics.
            chosen = [v for v in (values or []) if v]
            if value:
                chosen.append(value)
            chosen = list(dict.fromkeys(chosen))
            if not chosen:
                return
            if len(chosen) == 1:
                conditions.append(f"LOWER({column}) = LOWER(?)")
                params.append(chosen[0])
            else:
                conditions.append(
                    f"LOWER({column}) IN ({','.join('?' for _ in chosen)})")
                params.extend(chosen)

        if query:
            # Free text across the fields a shopper actually reasons about.
            #
            # ANY term, not ALL: this is a candidate pool, and `SearchEngine.matches`
            # is the authority that decides relevance. Requiring every word here
            # dropped real matches such as "freshers red dress", where "freshers"
            # is an occasion keyword that never appears in a product title.
            terms = [t for t in str(query).split() if t]
            any_of = []
            for term in terms[:8]:
                any_of.append(
                    "(LOWER(title) LIKE ? OR LOWER(brand) LIKE ? "
                    "OR LOWER(category) LIKE ? OR LOWER(color) LIKE ? "
                    "OR LOWER(pattern) LIKE ? OR LOWER(fabric) LIKE ? "
                    "OR LOWER(occasion) LIKE ?)")
                like = f"%{term.casefold()}%"
                params.extend([like] * 7)
            if any_of:
                conditions.append("(" + " OR ".join(any_of) + ")")

        if min_price is not None:
            conditions.append("price >= ?")
            params.append(min_price)
        if max_price is not None:
            conditions.append("price <= ?")
            params.append(max_price)
        if min_price_inr is not None:
            # price_inr is the normalised INR value. Rows written before the
            # multi-currency schema (and local imports) have no price_inr, so fall
            # back to price rather than dropping them from every budget search.
            conditions.append("COALESCE(price_inr, price) >= ?")
            params.append(min_price_inr)
        if max_price_inr is not None:
            conditions.append("COALESCE(price_inr, price) <= ?")
            params.append(max_price_inr)

        if min_quality is not None:
            conditions.append("COALESCE(tryon_quality, 0) >= ?")
            params.append(min_quality)
        if min_discount is not None:
            conditions.append("COALESCE(discount_pct, 0) >= ?")
            params.append(min_discount)
        if available_only:
            conditions.append("COALESCE(available, 1) = 1")

        add_multi("brand", brand, brands)
        add_multi("category", category, categories)
        add_multi("source", source, sources)
        add_multi("color_family", color_family, colors)

        for column, value in (("occasion", occasion), ("pattern", pattern),
                              ("fabric", fabric), ("sleeve", sleeve),
                              ("neckline", neckline), ("fit", fit),
                              ("gender", gender)):
            if value:
                conditions.append(f"LOWER({column}) = LOWER(?)")
                params.append(value)

        if color:
            conditions.append("(LOWER(color) LIKE LOWER(?) OR LOWER(title) LIKE LOWER(?))")
            params.extend([f"%{color}%", f"%{color}%"])

        where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
        return where, params

    def search_products(
        self,
        query: Optional[str] = None,
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
        brand: Optional[str] = None,
        category: Optional[str] = None,
        occasion: Optional[str] = None,
        color: Optional[str] = None,
        source: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
        *,
        sort: Optional[str] = None,
        brands=None, categories=None, sources=None, colors=None,
        color_family=None, pattern=None, fabric=None, sleeve=None,
        neckline=None, fit=None, gender=None, min_quality=None,
        min_discount=None, available_only=False, max_price_inr=None,
        min_price_inr=None,
    ) -> List[Product]:
        """Search products with the full filter set, sorting and pagination."""
        conn = self._get_conn()
        try:
            where, params = self._build_filters(
                query=query, min_price=min_price, max_price=max_price,
                brand=brand, brands=brands, category=category,
                categories=categories, occasion=occasion, color=color,
                color_family=color_family, colors=colors, pattern=pattern,
                fabric=fabric, sleeve=sleeve, neckline=neckline, fit=fit,
                gender=gender, source=source, sources=sources,
                min_quality=min_quality, min_discount=min_discount,
                available_only=available_only, max_price_inr=max_price_inr,
                min_price_inr=min_price_inr)
            sql = (f"SELECT * FROM products {where} "
                   f"ORDER BY {self.sort_expression(sort)} LIMIT ? OFFSET ?")
            params.extend([limit, offset])
            rows = conn.execute(sql, params).fetchall()
            return [Product.from_db_row(dict(r)) for r in rows]
        finally:
            self._close_if_owned(conn)

    def count_matching(self, **filters) -> int:
        """Count using the exact same WHERE builder as search_products."""
        conn = self._get_conn()
        try:
            where, params = self._build_filters(**filters)
            return conn.execute(f"SELECT COUNT(*) FROM products {where}", params).fetchone()[0]
        finally:
            self._close_if_owned(conn)

    def facets(self, **filters) -> dict:
        """Distinct values for building filter UI. Applies the active filters so
        the options narrow with the search instead of offering dead ends."""
        conn = self._get_conn()
        try:
            where, params = self._build_filters(**filters)
            base = where if where else "WHERE 1"
            out: Dict[str, list] = {}
            for column in ("source", "category", "color_family", "pattern",
                           "fabric", "sleeve", "neckline", "gender", "brand",
                           "occasion"):
                rows = conn.execute(
                    f"SELECT {column} AS value, COUNT(*) AS n FROM products {base} "
                    f"AND {column} IS NOT NULL AND {column} != '' "
                    f"GROUP BY {column} ORDER BY n DESC LIMIT 60", params).fetchall()
                out[column] = [{"value": r["value"], "count": r["n"]} for r in rows]
            stats = conn.execute(
                f"SELECT MIN(price_inr) AS lo, MAX(price_inr) AS hi, COUNT(*) AS n "
                f"FROM products {base}", params).fetchone()
            out["price_range"] = {"min": stats["lo"], "max": stats["hi"]}
            out["total"] = stats["n"]
            return out
        finally:
            self._close_if_owned(conn)

    def count_products(self, **filters) -> int:
        """Count products matching simple equality filters."""
        conn = self._get_conn()
        try:
            conditions = []
            params: List[Any] = []

            allowed = {"source", "brand", "category", "occasion", "color", "currency"}
            if set(filters) - allowed:
                raise ValueError("Unknown product filter")
            for key, val in filters.items():
                if val is not None:
                    conditions.append(f"LOWER({key}) = LOWER(?)")
                    params.append(val)

            where_clause = ""
            if conditions:
                where_clause = "WHERE " + " AND ".join(conditions)

            cursor = conn.execute(
                f"SELECT COUNT(*) FROM products {where_clause}", params
            )
            return cursor.fetchone()[0]
        finally:
            self._close_if_owned(conn)

    # ── Looks & favourites ───────────────────────────────────────────────

    def save_look(self, *, name, owner="local", person_path=None, result_path=None,
                  garment_path=None, product_id=None, category=None,
                  preset=None, seed=None, metrics=None) -> int:
        conn = self._get_conn()
        try:
            cursor = conn.execute(
                """INSERT INTO looks
                   (owner, name, person_path, result_path, garment_path, product_id,
                    category, preset, seed, metrics)
                   VALUES (?,?,?,?,?,?,?,?,?,?)
                   RETURNING id""",
                (owner, name, person_path, result_path, garment_path, product_id,
                 category, preset, seed, json.dumps(metrics) if metrics else None))
            inserted = cursor.fetchone()[0]
            conn.commit()
            return inserted
        finally:
            self._close_if_owned(conn)

    def list_looks(self, limit: int = 100, owner="local") -> List[Dict]:
        conn = self._get_conn()
        try:
            rows = conn.execute(
                "SELECT * FROM looks WHERE owner = ? ORDER BY id DESC LIMIT ?",
                (owner, limit)).fetchall()
            out = []
            for row in rows:
                item = dict(row)
                try:
                    item["metrics"] = json.loads(item["metrics"]) if item["metrics"] else None
                except (json.JSONDecodeError, TypeError):
                    item["metrics"] = None
                out.append(item)
            return out
        finally:
            self._close_if_owned(conn)

    def delete_look(self, look_id: int, owner="local") -> bool:
        conn = self._get_conn()
        try:
            cursor = conn.execute("DELETE FROM looks WHERE id = ? AND owner = ?",
                                  (look_id, owner))
            conn.commit()
            return cursor.rowcount > 0
        finally:
            self._close_if_owned(conn)

    def toggle_favourite(self, product_id: int, note=None, owner="local") -> bool:
        """Add if absent, remove if present. Returns True when now favourited."""
        conn = self._get_conn()
        try:
            exists = conn.execute(
                "SELECT id FROM favourites WHERE product_id = ? AND owner = ?",
                (product_id, owner)).fetchone()
            if exists:
                conn.execute("DELETE FROM favourites WHERE product_id = ? AND owner = ?",
                             (product_id, owner))
                conn.commit()
                return False
            conn.execute(
                "INSERT INTO favourites (owner, product_id, note) VALUES (?, ?, ?)",
                (owner, product_id, note))
            conn.commit()
            return True
        finally:
            self._close_if_owned(conn)

    def list_favourites(self, owner="local") -> List[Dict]:
        conn = self._get_conn()
        try:
            rows = conn.execute(
                """SELECT f.id AS favourite_id, f.note, f.created_at AS saved_at,
                          p.*
                   FROM favourites f JOIN products p ON p.id = f.product_id
                   WHERE f.owner = ?
                   ORDER BY f.id DESC""", (owner,)).fetchall()
            return [dict(r) for r in rows]
        finally:
            self._close_if_owned(conn)

    def get_products_by_ids(self, ids: List[int]) -> List[Product]:
        """Fetch multiple products by their IDs, preserving order."""
        if not ids:
            return []
        conn = self._get_conn()
        try:
            placeholders = ",".join("?" for _ in ids)
            cursor = conn.execute(
                f"SELECT * FROM products WHERE id IN ({placeholders})", ids
            )
            rows = cursor.fetchall()
            products_map = {
                dict(r)["id"]: Product.from_db_row(dict(r)) for r in rows
            }
            return [products_map[pid] for pid in ids if pid in products_map]
        finally:
            self._close_if_owned(conn)

    # ── Scrape Log ───────────────────────────────────────────────────────

    def log_scrape(self, log: ScrapeLog) -> int:
        """Record a scraping operation in the log."""
        conn = self._get_conn()
        try:
            cursor = conn.execute(
                """
                INSERT INTO scrape_log
                    (query, source, status, items_found,
                     error_message, duration_ms)
                VALUES (?, ?, ?, ?, ?, ?)
                RETURNING id
                """,
                (
                    log.query,
                    log.source,
                    log.status,
                    log.items_found,
                    log.error_message,
                    log.duration_ms,
                ),
            )
            inserted = cursor.fetchone()[0]
            conn.commit()
            return inserted
        finally:
            self._close_if_owned(conn)

    # ── Cache Operations ─────────────────────────────────────────────────

    def get_cache_entry(self, cache_key: str) -> Optional[Dict]:
        """Retrieve a cache entry and bump its hit count + access time."""
        conn = self._get_conn()
        try:
            cursor = conn.execute(
                "SELECT * FROM cache_entries WHERE cache_key = ?",
                (cache_key,),
            )
            row = cursor.fetchone()
            if row is None:
                return None

            # Bump hit count and last_accessed
            conn.execute(
                f"""
                UPDATE cache_entries
                SET hit_count = hit_count + 1,
                    last_accessed = {self._now()}
                WHERE cache_key = ?
                """,
                (cache_key,),
            )
            conn.commit()

            row_dict = dict(row)
            row_dict["result_ids"] = json.loads(row_dict["result_ids"])
            return row_dict
        finally:
            self._close_if_owned(conn)

    def set_cache_entry(self, cache_key: str, result_ids: List[int]):
        """Create or update a cache entry."""
        conn = self._get_conn()
        try:
            conn.execute(
                f"""
                INSERT INTO cache_entries (cache_key, result_ids)
                VALUES (?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    result_ids = excluded.result_ids,
                    hit_count = cache_entries.hit_count + 1,
                    last_accessed = {self._now()},
                    created_at = {self._now()}
                """,
                (cache_key, json.dumps(result_ids)),
            )
            conn.commit()
        finally:
            self._close_if_owned(conn)

    def evict_lru_cache(self, max_entries: int):
        """Remove least-recently-used cache entries beyond max_entries."""
        conn = self._get_conn()
        try:
            conn.execute(
                """
                DELETE FROM cache_entries
                WHERE id NOT IN (
                    SELECT id FROM cache_entries
                    ORDER BY last_accessed DESC, id DESC
                    LIMIT ?
                )
                """,
                (max_entries,),
            )
            conn.commit()
        finally:
            self._close_if_owned(conn)

    def cache_entry_count(self) -> int:
        """Return number of cache entries."""
        conn = self._get_conn()
        try:
            cursor = conn.execute("SELECT COUNT(*) FROM cache_entries")
            return cursor.fetchone()[0]
        finally:
            self._close_if_owned(conn)

    def clear_cache(self):
        conn = self._get_conn()
        try:
            conn.execute("DELETE FROM cache_entries")
            conn.commit()
        finally:
            self._close_if_owned(conn)

    def delete_cache_entry(self, key):
        conn = self._get_conn()
        try:
            conn.execute("DELETE FROM cache_entries WHERE cache_key=?", (key,))
            conn.commit()
        finally:
            self._close_if_owned(conn)

    # ── Cleanup ──────────────────────────────────────────────────────────

    def close(self):
        """Close the underlying connection if we own it."""
        if self._conn is not None and not self._owns_conn:
            pass  # caller owns it
        elif self._conn is not None:
            self._conn.close()
            self._conn = None
