"""Find wallets: winners from the sports leaderboards, everyone else from the trades in big settled games."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from . import config
from .client import PolymarketClient

log = logging.getLogger(__name__)

UPSERT = """
INSERT INTO sources (wallet, name, x_handle, discovered_via)
VALUES (%s, %s, %s, ARRAY[%s::text])
ON CONFLICT (wallet) DO UPDATE SET
    name = COALESCE(EXCLUDED.name, sources.name),
    x_handle = COALESCE(NULLIF(EXCLUDED.x_handle, ''), sources.x_handle),
    discovered_via = CASE WHEN %s::text = ANY(sources.discovered_via) THEN sources.discovered_via
                          ELSE sources.discovered_via || %s::text END
"""


def _add(conn, wallet: str, name: str | None, x: str | None, via: str) -> None:
    _add_many(conn, [(wallet, name, x)], via)


def _add_many(conn, rows: list[tuple], via: str) -> None:
    if rows:
        with conn.cursor() as cur:
            cur.executemany(UPSERT, [(w.lower(), n or None, x or None, via, via, via) for w, n, x in rows])


def from_leaderboards(conn, client: PolymarketClient) -> int:
    n = 0
    for period, sort_by, limit in config.LEADERBOARD_BOARDS:
        if limit <= 0:
            continue
        rows = client.leaderboard(period, sort_by, limit)
        batch = [(r["user_id"], r.get("user_name"), r.get("x_username")) for r in rows if r.get("user_id")]
        _add_many(conn, batch, f"lb:{period}:{sort_by}".lower())
        n += len(batch)
        conn.commit()
        log.info("leaderboard %s/%s: %d wallets", period, sort_by, len(rows))
    return n


def from_big_games(conn, client: PolymarketClient, days: int | None = None, events: int | None = None) -> int:
    """Walk the trades of the biggest recently settled sports events. This is how losers get in."""
    days = days or config.LOSER_EVENT_DAYS
    events = events or config.LOSER_EVENTS
    now = datetime.now(timezone.utc)
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    evs = client.gamma_big_closed_events((now - timedelta(days=days)).strftime(fmt), now.strftime(fmt), events)
    seen: set[str] = set()
    for ev in evs:
        eid = str(ev.get("id"))
        batch = []
        for t in client.event_trades(eid, config.LOSER_MIN_TRADE_USDC):
            w = (t.get("proxy_wallet") or "").lower()
            if w and w not in seen:
                seen.add(w)
                batch.append((w, t.get("name") or t.get("pseudonym"), None))
        _add_many(conn, batch, "trades:big-games")
        conn.commit()
    log.info("big games: %d events, %d wallets", len(evs), len(seen))
    return len(seen)
