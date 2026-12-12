"""One small adapter over SQLite and Postgres.

The catalogue and the account store were written against sqlite3's connection
API: `?` placeholders, named `:params`, `row["column"]`, `row[0]`, `commit()`,
`executescript()`. Instead of rewriting a hundred queries for Postgres, this
class reproduces exactly that surface on top of psycopg, so the same SQL runs on
both engines.

The dialect then only shows up in three places:

* the placeholder style (`?` and `:name` versus `%s` and `%(name)s`),
* the DDL, which lives in `SCHEMA_SQL` / `POSTGRES_SCHEMA_SQL`,
* and connection lifetime. SQLite connections are cheap and per call; a Postgres
  connection is a network round trip, so those are kept per thread.

Nothing above this file needs to know which engine it is talking to. That is the
point: the SQLite path is what the tests and the laptop use, and the Postgres
path is what a serverless deployment uses, and they execute the same statements.
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

POSTGRES_PREFIXES = ("postgres://", "postgresql://")


class Row:
    """A result row that answers to both a column name and a position.

    sqlite3.Row and psycopg's dict_row each support one of those, and the
    existing queries use both: `row["n"]` for aggregates and `row[0]` for ids.
    """

    __slots__ = ("_values", "_index")

    def __init__(self, values, index):
        self._values = tuple(values)
        self._index = dict(index)

    def __getitem__(self, key):
        if isinstance(key, (int, slice)):
            return self._values[key]
        return self._values[self._index[key]]

    def __len__(self):
        return len(self._values)

    def __iter__(self):
        return iter(self._values)

    def keys(self):
        return list(self._index)

    def values(self):
        return list(self._values)

    def items(self):
        return [(name, self._values[position]) for name, position in self._index.items()]

    def get(self, key, default=None):
        position = self._index.get(key)
        return default if position is None else self._values[position]

    def __repr__(self):
        return f"Row({dict(self.items())!r})"


class Cursor:
    """The slice of DB-API cursor that this codebase actually uses."""

    def __init__(self, rows, rowcount, lastrowid=None):
        self._rows = rows
        self._next = 0
        self.rowcount = rowcount
        self.lastrowid = lastrowid

    def fetchone(self):
        if self._next >= len(self._rows):
            return None
        row = self._rows[self._next]
        self._next += 1
        return row

    def fetchall(self):
        rows = self._rows[self._next:]
        self._next = len(self._rows)
        return rows

    def fetchmany(self, size=1):
        rows = self._rows[self._next:self._next + size]
        self._next += len(rows)
        return rows

    def __iter__(self):
        return iter(self.fetchall())

    def close(self):
        self._rows = []


def _translate(sql: str) -> str:
    """Rewrite sqlite-style placeholders as psycopg ones, ignoring quoted text."""
    out = []
    index = 0
    length = len(sql)
    quote = None
    while index < length:
        char = sql[index]
        if quote:
            out.append(char)
            if char == quote:
                # A doubled quote inside a literal is not a terminator.
                if index + 1 < length and sql[index + 1] == quote:
                    out.append(quote)
                    index += 2
                    continue
                quote = None
            index += 1
            continue
        if char in ("'", '"'):
            quote = char
            out.append(char)
            index += 1
            continue
        if char == "?":
            out.append("%s")
            index += 1
            continue
        if char == ":" and index + 1 < length and sql[index + 1] == ":":
            # A Postgres cast (`now()::text`), not a named parameter.
            out.append("::")
            index += 2
            continue
        if char == ":" and index + 1 < length and (sql[index + 1].isalpha() or sql[index + 1] == "_"):
            end = index + 1
            while end < length and (sql[end].isalnum() or sql[end] == "_"):
                end += 1
            out.append("%(" + sql[index + 1:end] + ")s")
            index = end
            continue
        out.append(char)
        index += 1
    return "".join(out)


class _SqliteSession:
    dialect = "sqlite"
    placeholder = "?"

    def __init__(self, connection):
        self.raw = connection

    def execute(self, sql, params=()):
        cursor = self.raw.execute(sql, params)
        rows = cursor.fetchall() if cursor.description else []
        return Cursor(rows, cursor.rowcount, cursor.lastrowid)

    def executemany(self, sql, rows=()):
        cursor = self.raw.executemany(sql, rows)
        return Cursor([], cursor.rowcount, cursor.lastrowid)

    def executescript(self, script):
        self.raw.executescript(script)
        return Cursor([], 0)

    def commit(self):
        self.raw.commit()

    def rollback(self):
        self.raw.rollback()

    def close(self):
        try:
            self.raw.close()
        except sqlite3.ProgrammingError:
            pass

    @property
    def closed(self):
        return False

    def has_table(self, name):
        row = self.raw.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
        return row is not None

    def columns(self, table):
        return {row[1] for row in self.raw.execute(f"PRAGMA table_info({table})")}


class _PostgresSession:
    dialect = "postgres"
    placeholder = "%s"

    def __init__(self, connection):
        self.raw = connection

    def execute(self, sql, params=()):
        with self.raw.cursor() as cursor:
            try:
                cursor.execute(_translate(sql), params)
            except Exception:
                # A failed statement aborts the whole transaction in Postgres;
                # without this, every later request on this thread would report
                # "transaction is aborted" instead of its own error.
                self.raw.rollback()
                raise
            rows = [_as_row(row) for row in cursor.fetchall()] if cursor.description else []
            return Cursor(rows, cursor.rowcount)

    def executemany(self, sql, rows=()):
        with self.raw.cursor() as cursor:
            try:
                cursor.executemany(_translate(sql), list(rows))
            except Exception:
                self.raw.rollback()
                raise
            return Cursor([], cursor.rowcount)

    def executescript(self, script):
        with self.raw.cursor() as cursor:
            try:
                for statement in _statements(script):
                    cursor.execute(statement)
            except Exception:
                self.raw.rollback()
                raise
        return Cursor([], 0)

    def commit(self):
        self.raw.commit()

    def rollback(self):
        self.raw.rollback()

    def close(self):
        self.raw.close()

    @property
    def closed(self):
        return bool(self.raw.closed)

    def has_table(self, name):
        row = self.raw.execute(
            "SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name=%s",
            (name,)).fetchone()
        return row is not None

    def columns(self, table):
        rows = self.raw.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name=%s", (table,)).fetchall()
        return {row["column_name"] for row in rows}


def _as_row(row):
    if isinstance(row, dict):
        names = list(row.keys())
        return Row([row[name] for name in names], {name: i for i, name in enumerate(names)})
    return row


def _statements(script: str):
    """Split a DDL script on semicolons that are not inside a literal."""
    statement = []
    quote = None
    for char in script:
        if quote:
            statement.append(char)
            if char == quote:
                quote = None
            continue
        if char in ("'", '"'):
            quote = char
            statement.append(char)
            continue
        if char == ";":
            text = "".join(statement).strip()
            if text:
                yield text
            statement = []
            continue
        statement.append(char)
    tail = "".join(statement).strip()
    if tail:
        yield tail


class Database:
    """A database URL, resolved to a session factory.

    Accepts a bare path (`data/catalog/products.db`), a `sqlite:///...` URL, or a
    `postgresql://...` URL. `DATABASE_URL` is the conventional name a host sets,
    and it is what `from_env` reads first.
    """

    def __init__(self, target=None):
        self.target = str(target or "")
        self.dialect = "postgres" if self._is_postgres(self.target) else "sqlite"
        self.persistent = self.dialect == "postgres"
        self._local = threading.local()
        if self.dialect == "postgres":
            self.dsn = self.target
        else:
            self.dsn = self._sqlite_path(self.target)

    @staticmethod
    def _is_postgres(target: str) -> bool:
        return target.lower().startswith(POSTGRES_PREFIXES)

    @staticmethod
    def _sqlite_path(target: str) -> str:
        text = str(target or "")
        if text.startswith("sqlite:///"):
            text = text[len("sqlite:///"):]
        elif text.startswith("sqlite://"):
            text = text[len("sqlite://"):]
        return text

    @classmethod
    def from_env(cls, default):
        import os
        return cls(os.getenv("DATABASE_URL") or default)

    @property
    def is_postgres(self) -> bool:
        return self.dialect == "postgres"

    @property
    def now_sql(self) -> str:
        """Portable "current time" expression for a TEXT timestamp column.

        `CURRENT_TIMESTAMP` yields a timestamp type in Postgres, which will not
        assign to TEXT without a cast, so the expression has to differ.
        """
        return "now()::text" if self.is_postgres else "CURRENT_TIMESTAMP"

    def connection(self):
        """A session for this thread.

        Postgres sessions are kept, because opening one is a network round trip.
        SQLite sessions are cheap and are closed by whoever opened them, which is
        what the catalogue code already does after every query.
        """
        if self.dialect == "postgres":
            session = getattr(self._local, "session", None)
            if session is None or session.closed:
                session = _PostgresSession(self._connect_postgres())
                self._local.session = session
            return session
        return _SqliteSession(self._connect_sqlite())

    def _connect_postgres(self):
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:  # pragma: no cover - deployment configuration
            raise RuntimeError(
                "Postgres support needs psycopg: pip install 'psycopg[binary]'"
            ) from exc
        dsn = self.dsn
        # Vercel/Neon hand out `postgres://`, which psycopg2 accepted but psycopg3
        # does not; normalise rather than fail with a confusing parse error.
        if dsn.startswith("postgres://"):
            dsn = "postgresql://" + dsn[len("postgres://"):]
        connection = psycopg.connect(dsn, row_factory=dict_row, connect_timeout=10)
        connection.autocommit = False
        return connection

    def _connect_sqlite(self):
        if self.dsn in (":memory:",):
            raise ValueError("Use one shared connection for an in-memory database")
        Path(self.dsn).parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.dsn, timeout=15, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=15000")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def execute(self, sql, params=()):
        session = self.connection()
        try:
            return session.execute(sql, params)
        finally:
            if not self.persistent:
                session.close()

    @contextmanager
    def transaction(self):
        session = self.connection()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            if not self.persistent:
                session.close()

    def has_table(self, name):
        session = self.connection()
        try:
            return session.has_table(name)
        finally:
            if not self.persistent:
                session.close()

    def columns(self, table):
        session = self.connection()
        try:
            return session.columns(table)
        finally:
            if not self.persistent:
                session.close()

    def close(self):
        session = getattr(self._local, "session", None)
        if session is not None:
            session.close()
            self._local.session = None

    def __repr__(self):
        target = self.dsn if not self.is_postgres else self.dsn.split("@")[-1]
        return f"Database({self.dialect}:{target})"