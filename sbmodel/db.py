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
    return psycopg.connect(url, row_factory=dict_row, autocommit=False, prepare_threshold=None)


def init_schema(conn: psycopg.Connection) -> None:
    conn.execute(SCHEMA.read_text())
    conn.commit()
