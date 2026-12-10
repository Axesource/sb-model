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
        conn = psycopg.connect(url, row_factory=dict_row, autocommit=False, prepare_threshold=None)
    except psycopg.OperationalError:
        print("DATABASE_URL check (password not shown):", describe_url(url))
        raise
    # Supabase's default statement timeout is too short for pruning and the P&L check; keep a ceiling anyway.
    conn.execute("SET statement_timeout = '30min'")
    conn.commit()
    return conn


def describe_url(url: str) -> dict:
    """Shape of a connection string, for debugging a bad secret without printing the password."""
    from urllib.parse import unquote
    raw = url
    url = url.strip().strip("'\"")
    scheme, _, rest = url.partition("://")
    creds, _, hostpart = rest.rpartition("@")
    user, _, pw = creds.partition(":")
    pw = unquote(pw)
    return {
        "scheme": scheme, "user": user, "host_and_db": hostpart,
        "password_length": len(pw), "password_has_brackets": "[" in pw or "]" in pw,
        "password_is_placeholder": "YOUR-PASSWORD" in pw.upper(),
        "has_surrounding_quotes_or_spaces": raw != url,
    }


def init_schema(conn: psycopg.Connection) -> None:
    conn.execute(SCHEMA.read_text())
    conn.commit()
