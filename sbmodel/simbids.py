"""The paper bets taken at the ask (before Dec 14) replayed as resting buys at the best bid (Hasan, Dec 15).

Each bet goes in at the best bid when it was logged (the midpoint less half the book's spread, a cent apart, where
the bid wasn't kept), with no fee, and counts only if the price traded down to that bid after the bet was logged and
before the start: the same test, prices and close the paper log grades its resting buys with (sbmodel.grading). A
bet that never filled is no bet. Read-only: it prints one "SIMBID {...}" line per bet and a "SIMBIDS {...}" summary,
the replay next to the record as it stands (the ask bets, and the resting buys since Dec 14).
"""
from __future__ import annotations

import json
import math

from . import grading as G

ASK_BETS = """
SELECT token_id, condition_id, logged_at, game_start, sport, event_title, outcome, market_type, price, cost, mid, bid,
       close_price, clv_pts, payout, stake, pnl
FROM paper_picks
WHERE is_pick AND entry = 'ask' AND graded_at IS NOT NULL AND payout IS NOT NULL AND payout <> 0.5
ORDER BY game_start, token_id
"""

# The resting buys since Dec 14 that filled, already graded at their bid: they stay as they are.
BID_BETS = """
SELECT token_id, clv_pts, payout, stake, pnl, bid
FROM paper_picks
WHERE is_pick AND entry = 'bid' AND filled AND graded_at IS NOT NULL AND payout IS NOT NULL AND payout <> 0.5
"""


def est_bid(mid: float) -> float:
    """The best bid from the logged midpoint: half a tick below it when the book was a tick wide (a midpoint between
    ticks), a tick below it otherwise."""
    t = G.tick(mid)
    steps = mid / t
    below = math.ceil(steps - 1e-6) - 1 if abs(steps - round(steps)) > 1e-6 else round(steps) - 1
    return round(below * t, 4)


def _stats(bets: list[dict]) -> dict:
    """CLV (points a bet, with its standard error and 95% low end), wins, ROI a bet (one unit each) and P&L."""
    n = len(bets)
    if not n:
        return {"bets": 0}
    clv = [b["clv"] for b in bets]
    mean = sum(clv) / n
    se = math.sqrt(sum((c - mean) ** 2 for c in clv) / (n - 1) / n) if n > 1 else None
    staked = sum(b["stake"] for b in bets)
    return {"bets": n, "clv": round(mean, 2), "clv_se": round(se, 2) if se is not None else None,
            "clv_low": round(mean - 1.96 * se, 2) if se is not None else None,
            "won_pct": round(100 * sum(1 for b in bets if b["payout"] >= 1) / n, 1),
            "roi_pct": round(100 * sum(b["roi"] for b in bets) / n, 1),
            "pnl": round(sum(b["pnl"] for b in bets), 2), "staked": round(staked, 2)}


def simulate(conn, client) -> tuple[list[dict], dict]:
    rows = conn.execute(ASK_BETS).fetchall()
    bids = conn.execute(BID_BETS).fetchall()
    conn.commit()
    out = []
    for r in rows:
        mid, price = float(r["mid"]), float(r["price"])
        bid = float(r["bid"]) if r["bid"] is not None else est_bid(mid)
        end, placed = int(r["game_start"].timestamp()), int(r["logged_at"].timestamp())
        try:
            pts = G._side_history(conn, client, r["token_id"], r["condition_id"], placed - 60, end)
        except Exception as e:  # prices unreadable: judged on the stored close, never filled
            conn.rollback()
            pts, err = [], str(e)
        else:
            err = None
        close = G._close_of(pts, end)
        stored = float(r["close_price"]) if r["close_price"] is not None else None
        close = close if close is not None else stored
        filled = bool(G.bid_filled(pts, placed, end, bid))
        strict = bool(G.bid_filled(pts, placed, end, bid - G.tick(bid)))
        payout, stake = float(r["payout"]), float(r["stake"] or 0)
        roi = payout / bid - 1
        out.append({
            "token_id": r["token_id"], "game": r["event_title"], "bet": r["outcome"], "market": r["market_type"],
            "sport": r["sport"], "starts": r["game_start"].isoformat(), "ask": price, "cost": float(r["cost"]),
            "bid": bid, "close": close, "stored_close": stored, "filled": filled, "filled_strict": strict,
            "clv_ask": float(r["clv_pts"]) if r["clv_pts"] is not None else None,
            "clv_bid": round(100 * (close - bid), 2) if close is not None else None,
            "payout": payout, "stake": stake, "roi_ask": round(payout / float(r["cost"]) - 1, 4),
            "roi_bid": round(roi, 4), "pnl_ask": float(r["pnl"] or 0),
            "pnl_bid": round(stake * roi, 2) if filled else 0.0, "error": err})
    as_is = [{"clv": b["clv_ask"], "payout": b["payout"], "roi": b["roi_ask"], "pnl": b["pnl_ask"],
              "stake": b["stake"]} for b in out if b["clv_ask"] is not None]
    replay = [{"clv": b["clv_bid"], "payout": b["payout"], "roi": b["roi_bid"], "pnl": b["pnl_bid"],
               "stake": b["stake"]} for b in out if b["filled"] and b["clv_bid"] is not None]
    every = [{"clv": b["clv_bid"], "payout": b["payout"], "roi": b["roi_bid"], "pnl": round(b["stake"] * b["roi_bid"], 2),
              "stake": b["stake"]} for b in out if b["clv_bid"] is not None]
    real = [{"clv": float(b["clv_pts"]), "payout": float(b["payout"]), "roi": float(b["payout"]) / float(b["bid"]) - 1,
             "pnl": float(b["pnl"] or 0), "stake": float(b["stake"] or 0)} for b in bids if b["clv_pts"] is not None]
    summary = {
        "ask_bets": len(out), "filled": sum(1 for b in out if b["filled"]),
        "filled_strict": sum(1 for b in out if b["filled_strict"]),
        "closes_changed": sum(1 for b in out if b["stored_close"] is not None and b["close"] is not None
                              and abs(b["close"] - b["stored_close"]) > 1e-9),
        "at_the_ask": _stats(as_is),          # the record as logged: the ask and the fee
        "at_the_bid": _stats(replay),         # the replay: filled resting buys only
        "every_bid_filled": _stats(every),    # if every resting buy had filled
        "record_now": _stats(as_is + real),   # the go-live record today (ask bets and the resting buys since)
        "record_replayed": _stats(replay + real),
    }
    return out, summary


def print_simulation(out: list[dict], summary: dict) -> None:
    for b in out:
        print("SIMBID " + json.dumps(b, default=str))
    print("SIMBIDS " + json.dumps(summary, default=str))
