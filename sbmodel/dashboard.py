"""The Claude dashboard's snapshots (schema dash, built by init-db). The page reads small tables, so it loads
quickly even when the database is slow; this takes them again from the live views, and reads the current
Polymarket price and order book of both sides of every market on the card.

Each table is replaced in one transaction: a reader keeps seeing the previous rows until it commits, and is
never blocked.
"""
from __future__ import annotations

import json
import logging
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from . import config

log = logging.getLogger(__name__)

PRICE_LOOKBACK_HOURS = 6
GAMMA_IDS_PER_CALL = 40  # condition ids go in the URL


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
    book = books(client, sorted({r["condition_id"] for r in sides})) if client else {}
    book_at = datetime.now(timezone.utc)
    rows = [(r["token_id"], r["condition_id"], r["outcome"],
             *(fresh.get(r["token_id"]) or old.get(r["token_id"]) or (None, None)),
             *(book.get(r["token_id"]) or (None, None, None, None)),
             book_at if r["token_id"] in book else None) for r in sides]
    try:
        conn.execute("DELETE FROM dash.sides_snap")
        with conn.cursor() as cur:
            cur.executemany("""INSERT INTO dash.sides_snap (token_id, condition_id, outcome, price, price_at,
                                                            bid, ask, liquidity, volume_24h, book_at)
                               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""", rows)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    # The book's midpoint should sit next to the price history's last point; a big gap would mean the two sides'
    # books are swapped.
    gaps = [abs((r[5] + r[6]) / 2 - r[3]) for r in rows if r[3] is not None and r[5] is not None]
    out = {"leaderboard": wallets, "positions": positions, "sides": len(rows), "priced_now": len(fresh),
           "with_book": len(book), "real_market": sum(1 for r in rows if is_real_market(r[5], r[6], r[8])),
           "median_gap_to_history": round(statistics.median(gaps), 4) if gaps else None,
           "gaps_over_5c": sum(1 for g in gaps if g > 0.05)}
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


def is_real_market(bid, ask, volume_24h) -> bool:
    """As dash.best_bets has it: a bid and an ask at most 5 cents apart, and $100 or more traded in 24 hours."""
    return (bid is not None and ask is not None and bid > 0 and ask < 1 and ask - bid <= 0.05
            and (volume_24h or 0) >= 100)


def books(client, condition_ids: list[str]) -> dict:
    """token_id -> (best bid, best ask, liquidity, 24-hour volume) for each open two-way market, from Gamma. Gamma's
    best bid and ask are the first outcome's; the second outcome's book is their mirror (bid 1 - ask, ask 1 - bid)."""
    out = {}
    for i in range(0, len(condition_ids), GAMMA_IDS_PER_CALL):
        chunk = condition_ids[i:i + GAMMA_IDS_PER_CALL]
        params = [("condition_ids", c) for c in chunk] + [("closed", "false"), ("limit", str(len(chunk) + 10))]
        try:
            markets = client.gamma("/markets", params) or []
        except Exception as e:  # a missing book only keeps those sides off the card
            log.warning("gamma books %d-%d: %s", i, i + len(chunk), e)
            continue
        for m in markets:
            tokens = m.get("clobTokenIds")
            try:
                tokens = json.loads(tokens) if isinstance(tokens, str) else list(tokens or [])
            except ValueError:
                continue
            bid, ask = _num(m.get("bestBid")), _num(m.get("bestAsk"))
            if len(tokens) != 2 or bid is None or ask is None or m.get("acceptingOrders") is False:
                continue
            liquidity = _num(m.get("liquidityNum", m.get("liquidity")))
            volume = _num(m.get("volume24hr"))
            out[str(tokens[0])] = (bid, ask, liquidity, volume)
            out[str(tokens[1])] = (round(1 - ask, 6), round(1 - bid, 6), liquidity, volume)
    return out


def _num(v):
    try:
        return None if v is None or v == "" else float(v)
    except (TypeError, ValueError):
        return None


def log_card(conn) -> int:
    """Paper-log the card's bets (strength 5 and up, with a stake): each side once, at the first card's price."""
    try:
        n = conn.execute(
            """INSERT INTO signals (day, condition_id, token_id, p_fair, p, cost, edge, strength, stake, reason)
               SELECT current_date, condition_id, token_id, mid, p_model, cost, edge_pts / 100, strength, stake,
                      'confidence ' || confidence || '; ask ' || price || '; for: ' || backed_by
                      || CASE WHEN against <> '' THEN '; against: ' || against ELSE '' END
               FROM dash.best_bets WHERE strength >= 5 AND stake > 0
               ON CONFLICT (token_id) DO NOTHING""").rowcount
        conn.commit()
        return n
    except Exception:
        conn.rollback()
        raise
