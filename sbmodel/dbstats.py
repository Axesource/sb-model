"""Where the database's space goes, and what is running in it. Read-only.

Each query has its own time limit and a failure is printed, not raised, so one slow query can't hide the rest.
"""
from __future__ import annotations

import json
import time

import psycopg

from . import config

GAME_DATE = r"-\d{4}-\d{2}-\d{2}(-|$)"  # game markets' event slugs end in their date


def dbstats(conn, limit: str = "5min") -> None:
    conn.commit()
    conn.autocommit = True
    try:
        conn.execute(f"SET statement_timeout = '{limit}'")
        _all(conn)
    finally:
        conn.execute("SET statement_timeout = '30min'")
        conn.autocommit = False


def _show(conn, label: str, sql: str, params=None, many: bool = False) -> None:
    t = time.time()
    try:
        rows = conn.execute(sql, params).fetchall()
    except psycopg.Error as e:
        print(f"{label} FAILED after {time.time() - t:.0f}s: {str(e).strip()}")
        return
    for r in rows if many else rows[:1]:
        print(label, json.dumps(dict(r), default=str))
    if time.time() - t > 5:
        print(f"{label} took {time.time() - t:.0f}s")


def project_ref(url: str | None) -> str:
    """The Supabase project's reference (an id, not a secret), from the pooler user or the direct host."""
    import re
    m = re.search(r"//postgres\.([a-z0-9]{20})[:@]", url or "") or re.search(r"@db\.([a-z0-9]{20})\.supabase\.co", url or "")
    return m.group(1) if m else "?"


def _all(conn) -> None:
    main = list(config.MAIN_LINES)
    print("PROJECT", project_ref(config.DATABASE_URL))
    _show(conn, "ACTIVITY", """
        SELECT pid, usename, application_name, backend_type, state, wait_event_type, wait_event,
               date_trunc('second', now() - xact_start) AS xact_age,
               date_trunc('second', now() - query_start) AS query_age, left(query, 160) AS query
        FROM pg_stat_activity
        WHERE datname = current_database() AND pid <> pg_backend_pid()
        ORDER BY xact_start NULLS LAST""", many=True)
    _show(conn, "LOCKS", """
        SELECT l.pid, l.mode, l.granted, c.relname FROM pg_locks l JOIN pg_class c ON c.oid = l.relation
        WHERE c.relname IN ('picks', 'tokens', 'markets', 'sources', 'scores', 'price_fetches')
          AND l.pid <> pg_backend_pid()
        ORDER BY l.granted, c.relname""", many=True)
    _show(conn, "TABLE", """
        SELECT relname, round(pg_total_relation_size(relid) / 1e6, 1) AS mb, n_live_tup, n_dead_tup
        FROM pg_stat_user_tables ORDER BY pg_total_relation_size(relid) DESC LIMIT 12""", many=True)
    _show(conn, "DB", "SELECT round(pg_database_size(current_database()) / 1e6) AS db_mb")
    _show(conn, "PICKS", "SELECT count(*) AS rows, count(DISTINCT wallet_id) AS wallets FROM picks")
    _show(conn, "SOURCES", """
        SELECT count(*) FILTER (WHERE active) AS active_wallets, count(*) FILTER (WHERE sync_capped) AS capped,
               count(*) FILTER (WHERE heavy) AS heavy,
               count(*) FILTER (WHERE heavy AND last_synced_ts > 0) AS heavy_synced FROM sources""")
    _show(conn, "NODATE", """
        SELECT count(*) AS games, count(*) FILTER (WHERE event_slug !~ %s) AS no_date_slug
        FROM markets WHERE is_game""", (GAME_DATE,))
    _show(conn, "SPLIT", """
        SELECT count(*) FILTER (WHERE market_type = ANY(%s)) AS main_markets,
               count(*) FILTER (WHERE NOT coalesce(market_type = ANY(%s), false)) AS other_markets
        FROM markets""", (main, main))
    _show(conn, "SPLIT", """
        SELECT count(*) AS tokens,
               count(*) FILTER (WHERE NOT EXISTS (SELECT 1 FROM picks p WHERE p.token = t.id))
                   AS tokens_without_picks
        FROM tokens t""")
    _show(conn, "SPLIT", """
        SELECT count(*) AS markets_without_picks FROM markets m
        WHERE NOT EXISTS (SELECT 1 FROM tokens t JOIN picks p ON p.token = t.id
                          WHERE t.condition_id = m.condition_id)""")
    # The dashboard's views, as the page reads them.
    for view in ("status", "leaderboard", "today_sides", "today_positions"):
        t = time.time()
        _show(conn, f"DASH {view}", f"SELECT count(*) AS rows FROM dash.{view}")
        print(f"DASH {view} read in {time.time() - t:.1f}s")
