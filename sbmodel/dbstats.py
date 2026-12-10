"""Where the database's space goes, and what is running in it. Read-only, and light: no full scans
of the big tables, which a free-tier database can't afford after a busy day.

Each query has its own time limit and a failure is printed, not raised, so one slow query can't hide the rest.
"""
from __future__ import annotations

import json
import time

import psycopg

from . import config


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
    _show(conn, "SOURCES", """
        SELECT count(*) FILTER (WHERE active) AS active_wallets, count(*) FILTER (WHERE sync_capped) AS capped,
               count(*) FILTER (WHERE heavy) AS heavy,
               count(*) FILTER (WHERE heavy AND last_synced_ts > 0) AS heavy_synced FROM sources""")
    # What a downloaded heavy bettor holds, to size the ones still waiting: looked up by wallet (the
    # picks key), never a scan of every pick.
    _show(conn, "HEAVY PICKS", """
        SELECT count(*) AS picks, count(DISTINCT p.wallet_id) AS wallets,
               (SELECT count(*) FROM sources WHERE heavy AND active AND last_synced_ts = 0) AS heavy_waiting,
               (SELECT count(*) FROM sources WHERE heavy AND NOT active) AS heavy_dropped,
               (SELECT count(*) FROM sources WHERE NOT heavy AND last_synced_ts > 0) AS others_synced,
               (SELECT reltuples::bigint FROM pg_class WHERE relname = 'picks') AS all_picks_estimate,
               round(pg_total_relation_size('picks')
                     / greatest((SELECT reltuples FROM pg_class WHERE relname = 'picks'), 1)) AS bytes_per_pick
        FROM picks p WHERE p.wallet_id IN (SELECT id FROM sources WHERE heavy AND last_synced_ts > 0)""")
    # The dashboard's views, as the page reads them.
    for view in ("status", "leaderboard", "today_sides", "today_positions"):
        t = time.time()
        _show(conn, f"DASH {view}", f"SELECT count(*) AS rows FROM dash.{view}")
        print(f"DASH {view} read in {time.time() - t:.1f}s")
