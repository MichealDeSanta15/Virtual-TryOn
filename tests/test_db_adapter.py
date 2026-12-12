"""The dialect bridge, tested without a database.

`_translate` is the only piece of Postgres support that runs on every machine,
and a mistake in it is a syntax error at request time, not at import time. These
cover the three shapes the queries actually use: `?`, `:name`, and a `::` cast.
"""
from edgeai.db import Database, Row, _statements, _translate


def test_positional_placeholders():
    assert _translate("SELECT * FROM t WHERE id = ? AND n = ?") == \
        "SELECT * FROM t WHERE id = %s AND n = %s"


def test_named_parameters():
    assert _translate("INSERT INTO t (a, b) VALUES (:a, :b)") == \
        "INSERT INTO t (a, b) VALUES (%(a)s, %(b)s)"


def test_postgres_cast_is_not_a_parameter():
    # `now()::text` must survive; a naive replace turns it into %(text)s.
    assert _translate("SET t = now()::text") == "SET t = now()::text"
    assert _translate("SET t = x::int, u = :value") == "SET t = x::int, u = %(value)s"


def test_quoted_text_is_left_alone():
    assert _translate("SELECT 'a?b', \"c:d\" FROM t WHERE x = ?") == \
        "SELECT 'a?b', \"c:d\" FROM t WHERE x = %s"


def test_doubled_quote_inside_a_literal():
    assert _translate("SELECT 'it''s ? fine' WHERE x = ?") == \
        "SELECT 'it''s ? fine' WHERE x = %s"


def test_ddl_is_split_on_semicolons_outside_literals():
    script = "CREATE TABLE a (id INT); INSERT INTO a VALUES ('x;y'); CREATE INDEX i ON a(id);"
    parts = list(_statements(script))
    assert len(parts) == 3
    assert parts[1] == "INSERT INTO a VALUES ('x;y')"


def test_row_indexes_by_name_and_position():
    row = Row([7, "Anne"], {"id": 0, "name": 1})
    assert row[0] == 7 and row["name"] == "Anne"
    assert row.get("missing", "fallback") == "fallback"
    assert dict(row) == {"id": 7, "name": "Anne"}
    assert list(row) == [7, "Anne"]


def test_url_resolution():
    assert Database("data/x.db").dialect == "sqlite"
    assert Database("sqlite:///data/x.db").dsn.endswith("data/x.db")
    assert Database("postgres://u:p@h/db").dialect == "postgres"
    assert Database("postgresql://u:p@h/db").is_postgres
    # Vercel and Neon hand out postgres://, which psycopg3 refuses; the adapter
    # normalises it before connecting.
    assert Database("postgres://u:p@h/db").is_postgres


def test_now_sql_differs_by_dialect():
    assert Database("data/x.db").now_sql == "CURRENT_TIMESTAMP"
    assert Database("postgresql://h/db").now_sql == "now()::text"