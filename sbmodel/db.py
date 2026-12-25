from __future__ import annotations

import logging
import time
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


log = logging.getLogger(__name__)


def init_schema(conn: psycopg.Connection, tries: int = 6, lock_wait: str = "60s", pause: float = 30) -> None:
    """Apply schema.sql. Its ALTER TABLE and CREATE OR REPLACE VIEW statements take each table's strongest lock, so
    another job reading or writing the same tables can block it for a long time or deadlock with it (the 03:00 UTC
    run on Dec 11 died that way). Wait at most lock_wait for each lock, then roll back and try again."""
    sql = SCHEMA.read_text()
    for attempt in range(1, tries + 1):
        try:
            conn.execute(f"SET LOCAL lock_timeout = '{lock_wait}'")
            conn.execute(sql)
            conn.commit()
            return
        except (psycopg.errors.DeadlockDetected, psycopg.errors.LockNotAvailable) as e:
            conn.rollback()
            if attempt == tries:
                raise
            log.warning("schema: %s (another job holds a lock); try %d of %d in %.0f s",
                        type(e).__name__, attempt + 1, tries, pause * attempt)
            time.sleep(pause * attempt)


def recent_run(conn: psycopg.Connection, commands: tuple[str, ...], hours: float):
    """When one of these commands last finished, if it did within the given hours; else None."""
    exists = conn.execute("SELECT to_regclass('public.pipeline_runs') IS NOT NULL AS ok").fetchone()["ok"]
    t = None
    if exists:
        t = conn.execute("""SELECT max(finished_at) AS t FROM pipeline_runs WHERE command = ANY(%s)
                            AND finished_at > now() - make_interval(secs => %s)""",
                         (list(commands), hours * 3600)).fetchone()["t"]
    conn.commit()
    return t


def last_start(conn: psycopg.Connection, commands: set[str]):
    """When the latest finished run of one of these commands started; None if none is on record."""
    t = None
    if conn.execute("SELECT to_regclass('public.pipeline_runs') IS NOT NULL AS ok").fetchone()["ok"]:
        t = conn.execute("SELECT max(started_at) AS t FROM pipeline_runs WHERE command = ANY(%s)",
                         (sorted(commands),)).fetchone()["t"]
    conn.commit()
    return t


def recent_nightly(conn: psycopg.Connection, hours: float = 12):
    """When a nightly last finished, if it did within the given hours; else None."""
    return recent_run(conn, ("nightly",), hours)


def nightly_due(conn: psycopg.Connection, hour: int, window: tuple[int, int] = (8, 22)) -> bool:
    """For a scheduled run that starts at this UTC hour: is the nightly due? Yes if none finished in 20 hours and
    US games have settled (inside window), or if none finished in 30 hours, at any hour."""
    if recent_nightly(conn, hours=20) is not None:
        return False
    return window[0] <= hour < window[1] or recent_nightly(conn, hours=30) is None


def record_run(conn: psycopg.Connection, command: str, started: float) -> None:
    conn.execute("INSERT INTO pipeline_runs (command, started_at) VALUES (%s, to_timestamp(%s))", (command, started))
    conn.commit()
