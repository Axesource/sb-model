"""The Claude dashboard's snapshots (schema dash, built by init-db). The page reads small tables, so it loads
quickly even when the database is slow; this takes them again from the live views, and reads the current
Polymarket price of both sides of every market on the card.

Each table is replaced in one transaction: a reader keeps seeing the previous rows until it commits, and is
never blocked.
"""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from . import config

log = logging.getLogger(__name__)

PRICE_LOOKBACK_HOURS = 6


def refresh(conn, client=None, log_signals: bool = False) -> dict:
    conn.commit()
    try:
        conn.execute("DELETE FROM dash.leaderboard_snap")
        wallets = conn.execute("INSERT INTO dash.leaderboard_snap SELECT * FROM dash.leaderboard_live").rowcount
        conn.execute("DELETE FROM dash.positions_snap")
        positions = conn.execute("INSERT INTO dash.positions_snap SELECT * FROM dash.positions_live").rowcount
        conn.execute("UPDATE dash.snap_meta SET taken_at = now()")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    sides = conn.execute(
        """SELECT t.token_id, t.condition_id, t.outcome FROM tokens t
           WHERE t.condition_id IN (SELECT DISTINCT condition_id FROM dash.positions_snap)
           ORDER BY t.token_id""").fetchall()
    old = {r["token_id"]: (r["price"], r["price_at"])
           for r in conn.execute("SELECT token_id, price, price_at FROM dash.sides_snap")}
    conn.commit()
    fresh = current_prices(client, [r["token_id"] for r in sides]) if client else {}
    rows = [(r["token_id"], r["condition_id"], r["outcome"],
             *(fresh.get(r["token_id"]) or old.get(r["token_id"]) or (None, None))) for r in sides]
    try:
        conn.execute("DELETE FROM dash.sides_snap")
        with conn.cursor() as cur:
            cur.executemany("""INSERT INTO dash.sides_snap (token_id, condition_id, outcome, price, price_at)
                               VALUES (%s, %s, %s, %s, %s)""", rows)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    out = {"leaderboard": wallets, "positions": positions, "sides": len(rows), "priced_now": len(fresh)}
    if log_signals:
        out["paper_signals"] = log_card(conn)
    return out


def current_prices(client, token_ids: list[str]) -> dict:
    """token_id -> (price, time) from the last point of its recent Polymarket price history."""
    end = int(time.time())
    start = end - PRICE_LOOKBACK_HOURS * 3600

    def one(token_id):
        try:
            pts = client.price_history(token_id, start, end, 300)
        except Exception as e:  # one market's history failing shouldn't stop the card
            log.warning("price %s: %s", token_id, e)
            return token_id, None
        if not pts:
            return token_id, None
        last = max(pts, key=lambda p: int(p["timestamp"]))
        return token_id, (float(last["price"]), datetime.fromtimestamp(int(last["timestamp"]), timezone.utc))

    with ThreadPoolExecutor(max_workers=config.WORKERS) as pool:
        return {t: v for t, v in pool.map(one, token_ids) if v}


def log_card(conn) -> int:
    """Paper-log the card's bets (strength 5 and up, with a stake): each side once, at the first card's price."""
    try:
        n = conn.execute(
            """INSERT INTO signals (day, condition_id, token_id, p_fair, p, cost, edge, strength, stake, reason)
               SELECT current_date, condition_id, token_id, price, p_model, cost, edge_pts / 100, strength, stake,
                      'confidence ' || confidence || '; for: ' || backed_by
                      || CASE WHEN against <> '' THEN '; against: ' || against ELSE '' END
               FROM dash.best_bets WHERE strength >= 5 AND stake > 0
               ON CONFLICT (token_id) DO NOTHING""").rowcount
        conn.commit()
        return n
    except Exception:
        conn.rollback()
        raise
