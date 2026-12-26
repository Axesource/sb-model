"""The Claude dashboard's snapshots (schema dash, built by init-db). The page reads small tables, so it loads
quickly even when the database is slow; this takes them again from the live views, and reads the current
Polymarket price and order book of both sides of every market on the card, then the full order book of each side
the card shows with an edge (the fill check: what our whole stake would pay).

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
MAX_FILL_GAP = 0.02      # a side is scored only if its best ask is within this of the midpoint (max_fill_gap_pts)
GAMMA_IDS_PER_CALL = 40  # condition ids go in the URL


def refresh(conn, client=None, log_signals: bool = False, sources=None, forecast=None) -> dict:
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
    bets = _bets(conn, client, forecast) if log_signals else {}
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
           "with_book": len(book), "real_market": sum(1 for r in rows if is_real_market(r[5], r[6])),
           "median_gap_to_history": round(statistics.median(gaps), 4) if gaps else None,
           "gaps_over_5c": sum(1 for g in gaps if g > 0.05)}
    if client is not None:
        try:
            out["fills"] = fill_check(conn, client)
        except Exception as e:  # without fills no side is bet, but the snapshot and the paper log go on
            conn.rollback()
            log.warning("fill check: %s", e)
            out["fills"] = {"error": str(e)[:200]}
    if log_signals:
        from .grading import log_picks, log_shadow
        out["paper_log"] = log_picks(conn, sources)  # the old card's log only goes on to compare
        out.update(bets)
        from .notify import push_new_bets
        out["phone_alerts"] = push_new_bets(conn)  # each new staked bet to Hasan's phone, now (sbmodel/notify.py)
        try:  # the shadow log is research: its failure doesn't stop the card
            out["shadow_log"] = log_shadow(conn)
        except Exception as e:
            log.warning("shadow log: %s", e)
            out["shadow_log"] = {"error": str(e)[:200]}
    return out


def _bets(conn, client, forecast=None) -> dict:
    """Hasan's rules decide the bets (sbmodel/rules.py), and each new one goes to his Discord (sbmodel/discord.py). They
    need only the positions, so they go before the card's prices, which take a minute or two to read: a bet decided 10
    minutes before a start has little time to fill as it is. forecast: this scan's price forecast (forecast.Scan), which the
    rules log, and use when they are told to; its own paper bets go in after theirs are sent."""
    from . import rules
    from .discord import send_new_bets
    out, calls = {}, forecast.get() if forecast else None
    if client is not None:
        try:
            out["rules"] = rules.run(conn, client, calls=calls)
        except Exception as e:
            conn.rollback()
            log.exception("rules")
            out["rules"] = {"error": str(e)[:200]}
    out["discord"] = send_new_bets(conn)
    if client is not None and forecast is not None:
        from .forecast import paper
        try:
            out["forecast"] = paper(conn, client, calls)
        except Exception as e:  # its bets are on paper: they never stop the scan
            conn.rollback()
            log.exception("the forecast's paper bets")
            out["forecast"] = {"error": str(e)[:200]}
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


def is_real_market(bid, ask, max_gap: float = MAX_FILL_GAP) -> bool:
    """As dash.best_bets has it: a bid and an ask, the best ask within max_gap of the midpoint (so the side could
    fill near the midpoint at all; the fill check then asks it of our whole stake)."""
    return (bid is not None and ask is not None and 0 < bid <= ask < 1
            and ask - (bid + ask) / 2 <= max_gap + 1e-9)


def fill(asks: list[dict], stake_usd: float) -> tuple[float | None, float | None, float]:
    """Buy stake_usd from an order book's asks, best price first: (average price paid, worst price reached, dollars
    filled). Dollars filled falls short of the stake when the book runs out."""
    levels = []
    for a in asks or []:
        try:
            p, size = float(a["price"]), float(a["size"])
        except (KeyError, TypeError, ValueError):
            continue
        if 0 < p < 1 and size > 0:
            levels.append((p, size))
    spent = shares = 0.0
    worst = None
    for p, size in sorted(levels):
        take = min(size, (stake_usd - spent) / p)
        spent += take * p
        shares += take
        worst = p
        if spent >= stake_usd - 1e-6:
            break
    if shares <= 0:
        return None, None, 0.0
    return spent / shares, worst, spent


def fill_check(conn, client) -> dict:
    """Ask 3's fill check, for each side dash.best_bets shows with an edge at the best ask (and each side only the
    top-20 paper switch gives one, so the shadow log can grade it the same way): read the side's CLOB order book
    and buy the fill check's stake from it (fill_check_pct of the bankroll, $100: the size the bet rule was fitted
    at; it was max_bet_pct, the most the card bets on one side, until that went to 5% on Dec 15). The card
    then prices the side at the average fill plus the fee, and bets it only if the whole stake fills with its
    worst price within max_fill_gap_pts of the midpoint."""
    prm = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM model_params")}
    stake = prm.get("bankroll", 10_000.0) * prm.get("fill_check_pct", prm.get("max_bet_pct", 0.01))
    tokens = [r["token_id"] for r in conn.execute(
        "SELECT DISTINCT token_id FROM dash.sides_scored WHERE has_edge OR edge_top20 > 0")]
    conn.commit()
    if not tokens:
        return {"checked": 0}

    def one(token_id):
        try:
            return token_id, fill(client.book(token_id).get("asks") or [], stake)
        except Exception as e:  # a side whose book can't be read isn't bet
            log.warning("book %s: %s", token_id, e)
            return token_id, None

    with ThreadPoolExecutor(max_workers=config.WORKERS) as pool:
        got = dict(pool.map(one, tokens))
    at = datetime.now(timezone.utc)
    rows = [(f[0], f[1], f[2], at, t) for t, f in got.items() if f is not None]
    try:
        with conn.cursor() as cur:
            cur.executemany("UPDATE dash.sides_snap SET fill_price = %s, fill_worst = %s, fill_usd = %s, fill_at = %s"
                            " WHERE token_id = %s", rows)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"checked": len(tokens), "read": len(rows), "stake": stake,
            "full_stake_fills": sum(1 for r in rows if r[2] >= stake - 0.01)}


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
