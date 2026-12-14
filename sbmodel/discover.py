"""Find wallets: winners from the sports leaderboards, everyone else from the trades in big settled games."""
from __future__ import annotations

import csv
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config
from .cleanup import NEUTRAL_BLOCK_DAYS, QUIET_BLOCK_DAYS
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
    """Upsert wallets, leaving out the ones cleanup removed: bots and hedgers for good, quiet and settled neutral
    wallets for a while."""
    if rows:
        gone = {r["wallet"] for r in conn.execute(
            """SELECT wallet FROM removed_wallets WHERE wallet = ANY(%s)
               AND (reason LIKE 'bot%%' OR removed_at > now() - make_interval(days => %s)
                    OR (reason LIKE 'neutral%%' AND removed_at > now() - make_interval(days => %s)))""",
            ([w.lower() for w, _, _ in rows], QUIET_BLOCK_DAYS, NEUTRAL_BLOCK_DAYS))}
        rows = [r for r in rows if r[0].lower() not in gone]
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
        if (period, sort_by) == ("all", "PNL"):
            with conn.cursor() as cur:
                cur.executemany("UPDATE sources SET lb_pnl = %s, lb_vol = %s WHERE wallet = %s",
                                [(_num(r.get("pnl")), _num(r.get("vol", r.get("volume"))), r["user_id"].lower())
                                 for r in rows if r.get("user_id")])
            conn.commit()
            log.info("most profitable in sports: %s", "; ".join(
                f"{r.get('user_name') or r.get('user_id')} {r.get('pnl')}" for r in rows[:15]))
            log.info("all-time sports profit at rank %s", ", ".join(
                f"{i}: {rows[i - 1].get('pnl')}" for i in (100, 250, 500, 750, 1000) if len(rows) >= i))
    return n


WALLET = re.compile(r"0x[0-9a-fA-F]{40}")


def _num(v):
    try:
        return None if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return None


def from_lists(conn, folder: str | None = None) -> dict:
    """Add the wallets in each wallets/<source>.csv: the first 0x address on a line, and the cell after it as
    the name. Lines without an address (a header, a note) are skipped."""
    out = {}
    for path in sorted(Path(folder or config.WALLET_LIST_DIR).glob("*.csv")):
        rows = {}
        with open(path, newline="") as f:
            for cells in csv.reader(f):
                at = next((i for i, c in enumerate(cells) if WALLET.fullmatch(c.strip())), None)
                if at is None:
                    continue
                name = cells[at + 1].strip() if len(cells) > at + 1 else ""
                rows[cells[at].strip().lower()] = (cells[at].strip().lower(), name or None, None)
        _add_many(conn, list(rows.values()), f"list:{path.stem}")
        conn.commit()
        out[path.stem] = len(rows)
    return out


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
