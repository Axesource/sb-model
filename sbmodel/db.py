from __future__ import annotations

from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from . import config

SCHEMA = Path(__file__).with_name("schema.sql")


def connect(url: str | None = None) -> psycopg.Connection:
    url = url or config.DATABASE_URL
    if not url:
        raise SystemExit("DATABASE_URL is not set")
    # prepare_threshold=None keeps it working through Supabase's pooler.
    try:
        return psycopg.connect(url, row_factory=dict_row, autocommit=False, prepare_threshold=None)
    except psycopg.OperationalError:
        print("DATABASE_URL check (password not shown):", describe_url(url))
        raise


def describe_url(url: str) -> dict:
    """Shape of a connection string, for debugging a bad secret without printing the password."""
    from urllib.parse import unquote, urlsplit
    u = urlsplit(url.strip())
    pw = unquote(u.password or "")
    return {
        "scheme": u.scheme, "user": u.username, "host": u.hostname, "port": u.port, "db": u.path.lstrip("/"),
        "password_length": len(pw), "password_has_brackets": "[" in pw or "]" in pw,
        "password_is_placeholder": "YOUR-PASSWORD" in pw.upper(),
        "has_surrounding_quotes_or_spaces": url != url.strip() or url[:1] in "'\"",
    }


def init_schema(conn: psycopg.Connection) -> None:
    conn.execute(SCHEMA.read_text())
    conn.commit()
