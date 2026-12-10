"""Nightly per-wallet scores: record, P&L, ROI, raw and lagged CLV, shrunk edge, bot flags."""
from __future__ import annotations

import logging
import math
import statistics
from collections import defaultdict
from datetime import date

from psycopg.types.json import Jsonb

from . import config

log = logging.getLogger(__name__)

EXCLUDE_FLAGS = {"arb_bot", "market_maker", "high_frequency", "flipper", "wash"}

OFF_MARKET = 0.25   # entry this far from the price 10 minutes later: a trade between related accounts, not a bet
FLIPPED = 0.5       # sold more than half of the position before the game: a trade, not a pick
NEAR_CERTAIN = 0.97
LUCK_Z = 1.96       # a tail or fade must clear the 95% luck range: |lagged CLV| > 1.96 standard errors
MAIN_LINES = set(config.MAIN_LINES)


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def _se(xs):
    return statistics.stdev(xs) / math.sqrt(len(xs)) if len(xs) > 1 else None


def classify(p: dict) -> str | None:
    """Why a pick is left out of a wallet's record and CLV (None = it counts)."""
    buy = float(p["buy_shares"] or 0)
    if buy <= 0:
        return "empty"
    if float(p["sell_shares"] or 0) / buy > FLIPPED:
        return "flipped"
    if p["lag_price"] is not None and abs(float(p["avg_price"]) - float(p["lag_price"])) >= OFF_MARKET:
        return "off_market"
    if float(p["avg_price"]) >= NEAR_CERTAIN:
        return "near_certain"
    if p.get("market_type") not in MAIN_LINES:
        return "side_market"
    return None


def score_wallet(all_picks: list[dict], fills_total: int, inplay_total: int, capped: bool,
                 heavy: bool = False) -> dict:
    kinds = [classify(p) for p in all_picks]
    picks = [p for p, k in zip(all_picks, kinds) if k is None]
    n_all = len(all_picks) or 1
    settled = [p for p in picks if p["settled"]]
    clv = [p for p in picks if p["lag_clv"] is not None]
    raw = [float(p["raw_clv"]) for p in picks if p["raw_clv"] is not None]
    lag = [float(p["lag_clv"]) for p in clv]
    staked = sum(float(p["buy_usdc"]) for p in settled)
    pnl = sum(float(p["pnl"]) for p in settled)
    wins = sum(1 for p in settled if float(p["payout"]) == 1.0)
    pushes = sum(1 for p in settled if float(p["payout"]) == 0.5)
    n = len(lag)
    lag_clv = _mean(lag)
    se = _se(lag)

    flags = []
    if kinds.count("near_certain") / n_all > 0.5:
        flags.append("arb_bot")
    if kinds.count("flipped") / n_all > 0.5:
        flags.append("flipper")
    if kinds.count("off_market") >= 5 and kinds.count("off_market") / n_all >= 0.1:
        flags.append("wash")
    by_cond = defaultdict(int)
    for p in all_picks:
        by_cond[p["condition_id"]] += 1
    if by_cond and sum(1 for v in by_cond.values() if v > 1) / len(by_cond) > 0.25:
        flags.append("market_maker")
    if fills_total and inplay_total / fills_total > 0.8:
        flags.append("in_play")
    if capped:
        flags.append("high_frequency")
    if heavy:
        flags.append("heavy")  # informational: synced through its positions

    sports = defaultdict(list)
    for p in picks:
        sports[p["sport"] or "?"].append(p)
    by_sport = {}
    for s, ps in sports.items():
        st = [p for p in ps if p["settled"]]
        stk = sum(float(p["buy_usdc"]) for p in st)
        pl = sum(float(p["pnl"]) for p in st)
        lg = [float(p["lag_clv"]) for p in ps if p["lag_clv"] is not None]
        by_sport[s] = {"n": len(ps), "settled": len(st), "pnl": round(pl, 2),
                       "roi": round(pl / stk, 4) if stk else None,
                       "lag_clv": round(_mean(lg), 3) if lg else None}

    eligible = n >= config.MIN_SETTLED and not (set(flags) & EXCLUDE_FLAGS)
    if set(flags) & EXCLUDE_FLAGS:
        role = "excluded"
    elif not eligible:
        role = "thin"
    elif se and lag_clv > LUCK_Z * se:
        role = "tail"
    elif se and lag_clv < -LUCK_Z * se and pnl < 0:
        role = "fade"
    else:
        role = "neutral"

    return {
        "n_picks": len(all_picks), "n_settled": len(settled), "n_clv": n,
        "wins": wins, "losses": len(settled) - wins - pushes, "pushes": pushes,
        "staked": round(staked, 2), "pnl": round(pnl, 2),
        "roi": round(pnl / staked, 5) if staked else None,
        "raw_clv": round(_mean(raw), 4) if raw else None,
        "lag_clv": round(lag_clv, 4) if lag_clv is not None else None,
        "lag_clv_se": round(se, 4) if se is not None else None,
        "shrunk_edge": round(lag_clv * n / (n + config.SHRINK_K), 4) if lag_clv is not None else None,
        "median_stake": round(statistics.median([float(p["buy_usdc"]) for p in picks]), 2) if picks else None,
        "by_sport": by_sport, "flags": flags, "eligible": eligible, "role": role,
    }


def score_all(conn, day: date | None = None) -> dict:
    day = day or date.today()
    picks = conn.execute(
        """SELECT s.wallet, t.condition_id, p.avg_price, p.buy_usdc, p.buy_shares, p.sell_shares, p.pnl,
                  p.payout, p.settled, p.raw_clv, p.lag_price, p.lag_clv, m.sport, m.market_type
           FROM picks p JOIN sources s ON s.id = p.wallet_id JOIN tokens t ON t.id = p.token
           JOIN markets m ON m.condition_id = t.condition_id
           WHERE p.buy_usdc >= %s""", (config.MIN_PICK_USDC,)).fetchall()
    by_wallet = defaultdict(list)
    for p in picks:
        by_wallet[p["wallet"]].append(p)
    fills = {r["wallet"]: r for r in conn.execute(
        """SELECT s.wallet, sum(p.n_fills + p.inplay_fills) AS n, sum(p.inplay_fills) AS inplay
           FROM picks p JOIN sources s ON s.id = p.wallet_id GROUP BY s.wallet""")}
    src = {r["wallet"]: r for r in conn.execute("SELECT wallet, sync_capped, heavy FROM sources")}
    roles = defaultdict(int)
    params = []
    for w, ps in by_wallet.items():
        f = fills.get(w) or {"n": 0, "inplay": 0}
        info = src.get(w) or {"sync_capped": False, "heavy": False}
        s = score_wallet(ps, f["n"], f["inplay"], info["sync_capped"], info["heavy"])
        roles[s["role"]] += 1
        params.append({**s, "wallet": w, "day": day, "by_sport_j": Jsonb(s["by_sport"])})
    with conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO scores (wallet, day, n_picks, n_settled, n_clv, wins, losses, pushes, staked, pnl, roi,
                       raw_clv, lag_clv, lag_clv_se, shrunk_edge, median_stake, by_sport, flags, eligible, role)
                   VALUES (%(wallet)s, %(day)s, %(n_picks)s, %(n_settled)s, %(n_clv)s, %(wins)s, %(losses)s,
                       %(pushes)s, %(staked)s, %(pnl)s, %(roi)s, %(raw_clv)s, %(lag_clv)s, %(lag_clv_se)s,
                       %(shrunk_edge)s, %(median_stake)s, %(by_sport_j)s, %(flags)s, %(eligible)s, %(role)s)
                   ON CONFLICT (wallet, day) DO UPDATE SET
                       n_picks=EXCLUDED.n_picks, n_settled=EXCLUDED.n_settled, n_clv=EXCLUDED.n_clv,
                       wins=EXCLUDED.wins, losses=EXCLUDED.losses, pushes=EXCLUDED.pushes, staked=EXCLUDED.staked,
                       pnl=EXCLUDED.pnl, roi=EXCLUDED.roi, raw_clv=EXCLUDED.raw_clv, lag_clv=EXCLUDED.lag_clv,
                       lag_clv_se=EXCLUDED.lag_clv_se, shrunk_edge=EXCLUDED.shrunk_edge,
                       median_stake=EXCLUDED.median_stake, by_sport=EXCLUDED.by_sport, flags=EXCLUDED.flags,
                       eligible=EXCLUDED.eligible, role=EXCLUDED.role""", params)
        # History: today's row for every wallet, older rows only for ranked wallets (90 days), so the table
        # grows by ~1 MB a day instead of ~9.
        cur.execute("""DELETE FROM scores WHERE day < %s
                       AND (role NOT IN ('tail', 'fade', 'neutral') OR day < %s::date - 90)""", (day, day))
    conn.commit()
    return dict(roles)


LEADERBOARD_SQL = """
SELECT s.wallet, src.name, src.x_handle, s.role, s.n_clv, s.n_settled, s.wins, s.losses, s.pushes,
       s.staked, s.pnl, s.roi, s.raw_clv, s.lag_clv, s.lag_clv_se, s.shrunk_edge, s.median_stake, s.flags,
       s.by_sport
FROM scores s JOIN sources src USING (wallet)
WHERE s.day = (SELECT max(day) FROM scores)
ORDER BY CASE s.role WHEN 'tail' THEN 0 WHEN 'fade' THEN 1 WHEN 'neutral' THEN 2 WHEN 'thin' THEN 3 ELSE 4 END,
         CASE WHEN s.role = 'fade' THEN s.shrunk_edge END ASC NULLS LAST,
         s.shrunk_edge DESC NULLS LAST
"""


def leaderboard(conn, limit: int = 50) -> list[dict]:
    return conn.execute(LEADERBOARD_SQL + " LIMIT %s", (limit,)).fetchall()


def summary(conn) -> dict:
    """Role counts, the strongest tails and fades, and coverage, for the nightly log and status reports."""
    day = "(SELECT max(day) FROM scores)"
    out = {"roles": {r["role"]: r["n"] for r in conn.execute(
        f"SELECT role, count(*) AS n FROM scores WHERE day = {day} GROUP BY role ORDER BY n DESC")}}
    out["coverage"] = dict(conn.execute(
        """SELECT count(*) AS picks, count(*) FILTER (WHERE settled) AS settled,
                  count(*) FILTER (WHERE lag_clv IS NOT NULL) AS with_clv
           FROM picks WHERE buy_usdc >= %s""", (config.MIN_PICK_USDC,)).fetchone())
    cols = """src.name, s.wallet, s.n_clv, s.n_settled, s.wins, s.losses, round(s.pnl) AS pnl,
              round(100 * s.roi, 1) AS roi_pct, round(s.raw_clv, 2) AS raw_clv, round(s.lag_clv, 2) AS lag_clv,
              round(s.lag_clv_se, 2) AS se, round(s.shrunk_edge, 2) AS shrunk, round(s.median_stake) AS med_stake"""
    out["top_tails"] = conn.execute(
        f"""SELECT {cols} FROM scores s JOIN sources src USING (wallet)
            WHERE s.day = {day} AND s.role = 'tail' ORDER BY s.shrunk_edge DESC LIMIT 15""").fetchall()
    out["top_fades"] = conn.execute(
        f"""SELECT {cols} FROM scores s JOIN sources src USING (wallet)
            WHERE s.day = {day} AND s.role = 'fade' ORDER BY s.shrunk_edge ASC LIMIT 10""").fetchall()
    out["by_sport"] = conn.execute(
        """SELECT m.sport, count(*) AS picks, count(DISTINCT p.wallet_id) AS wallets,
                  round(avg(p.lag_clv)::numeric, 2) AS avg_lag_clv
           FROM picks p JOIN tokens t ON t.id = p.token JOIN markets m ON m.condition_id = t.condition_id
           WHERE p.buy_usdc >= %s GROUP BY m.sport ORDER BY picks DESC LIMIT 20""",
        (config.MIN_PICK_USDC,)).fetchall()
    # How trustworthy each kind of market's prices are: thin markets show a midpoint far from where people trade.
    out["by_market_type"] = conn.execute(
        """SELECT coalesce(m.market_type, '?') AS market_type, count(*) AS picks,
                  count(p.lag_clv) AS with_clv,
                  round(avg(p.lag_clv)::numeric, 2) AS avg_lag_clv,
                  round(avg(abs(p.avg_price - p.lag_price))::numeric, 3) AS avg_gap,
                  round(avg((abs(p.avg_price - p.lag_price) >= %s)::int)::numeric, 3) AS off_market,
                  round(avg((p.sell_shares > %s * p.buy_shares)::int)::numeric, 3) AS flipped,
                  round(sum(p.buy_usdc)) AS usdc
           FROM picks p JOIN tokens t ON t.id = p.token JOIN markets m ON m.condition_id = t.condition_id
           WHERE p.buy_usdc >= %s GROUP BY 1 ORDER BY picks DESC LIMIT 40""",
        (OFF_MARKET, FLIPPED, config.MIN_PICK_USDC)).fetchall()
    return out

