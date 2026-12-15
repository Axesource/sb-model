"""Nightly per-wallet scores: record, P&L, ROI, net units, raw and lagged CLV, shrunk edge, rating, bot flags.

Everything is over the last 90 days, except a wallet's lifetime sports profit and volume, which Polymarket's
all-time sports leaderboard gives for its top 1,000 (about $86k profit and up).

Roles
  tail        lagged CLV beats luck (more than 1.96 standard errors above zero) and the wallet is up money
              over the 90 days (P&L, ROI and net units all positive).
  light_tail  shown as "hold": lagged CLV beats luck, but the wallet is down over the 90 days, a proven lifetime
              winner in a slump (on the all-time board, up for its lifetime, and up before the 90 days). Since
              Dec 15 it doesn't move the model (hold_weight 0) and only adds confidence, like a fade; once its 90
              days are up money it is a tail at the next nightly, as the tail rule is checked first.
  fade        lagged CLV that far below zero, CLV from its own fills below zero too, and the wallet lost money:
              a loser who keeps buying the wrong side, not one who only pays the vig.
  neutral     50+ bets with CLV and none of those; thin under 50; excluded for bot and hedging flags.
  big bettor  bets with CLV averaging BIG_AVG_BET ($10,000) or more, BIG_MIN_BETS (5) to 49 of them (flag
              big_bettor; Dec 15, Hasan): beating the close is a lagged CLV above zero instead of the luck test, so
              it is a tail when also up money, a hold when down but a proven lifetime winner, and otherwise thin
              (never a fade or neutral under 50 bets). From 50 bets it is judged like any other wallet. Its rating
              still starts at its lifetime record and moves toward its bets as they add up, so a 5-bet record moves
              the card little.
  consistent  a hold too (flag consistent_winner; Dec 15, Hasan), if not already a tail or hold: WINNER_MIN_SETTLED
  winner      (100) settled bets or more, WINNER_WIN_RATE (70%) of them won, clearly up (ROI WINNER_MIN_ROI, 5%,
              and WINNER_MIN_PNL, $1,000, or more), not mostly favourites (median price at most WINNER_MAX_PRICE,
              70c: winning 75% at 80c is losing money), its lagged CLV not clearly below zero (inside or above the
              luck range) and its rating above zero. It wins more than its prices say but the closing line doesn't
              back it yet, so, like the other holds, it adds confidence and doesn't move the card; a winner whose
              CLV clears the luck range is a tail by the tail rule, checked first.

Rating (cents of edge per share; ranks each list and sets how far a wallet moves the model)
  The lifetime record sets a starting rating and the 90 days move it, more the more the wallet has bet:
    start    = 100 x (lifetime P&L - 90-day P&L) / (lifetime volume - 90-day stake) x average price
               x m_life / (m_life + RESULTS_K), m_life = m x (lifetime volume - 90-day stake) / 90-day stake
               (0 for a wallet that isn't on the all-time board)
    CLV      = start + (lagged CLV - start) x n / (n + SHRINK_K), n = bets with CLV
    results  = start + (100 x P&L / shares bought - start) x m / (m + RESULTS_K), where P&L per share bought is
               ROI x average price, and m is the settled bets' effective number, (sum of stakes)^2 / sum of
               stakes^2, so a few huge bets count as a few tries, not hundreds
    rating   = CLV_WEIGHT x CLV + (1 - CLV_WEIGHT) x results
  A fade's rating is its shrunk CLV alone, lagged CLV x n / (n + SHRINK_K): much of a loser's loss is the vig,
  which fading them doesn't win back.

Rating in each sport (by_sport[sport]["rating"], what the card uses for a position in that sport)
  The overall rating's two parts, each moved toward the wallet's record in that sport by its number of bets
  there: CLV toward its mean lagged CLV in the sport with SHRINK_K, results toward its mean P&L per share bought
  in the sport with RESULTS_K; a fade's toward its lagged CLV in the sport with SHRINK_K. A sport it barely bets
  keeps about its overall rating. The backtest's walk-forward kept this (research/results/ask4_paired.json): the
  card's sides beat the close by 0.09 points more, over 90 days, than with one rating for every sport.
"""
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
    if p.get("settled") and p.get("payout") is not None and float(p["payout"]) == 0.5:
        # Polymarket refunded the market at 50/50 (a cancelled or duplicate match, or a line that pushed). Some
        # wallets buy these at 49c, knowing they pay 50c: a sure cent, not a side, and with a closing line of
        # 50c a "beat the close" that tells nothing (Dec 15: 9 of 67 tails made most of their money this way).
        return "refunded"
    return None


def score_wallet(all_picks: list[dict], fills_total: int, inplay_total: int, capped: bool,
                 heavy: bool = False, lifetime: tuple | None = None) -> dict:
    """lifetime: (all-time sports P&L, all-time sports volume) from the leaderboard, or None if not on it."""
    kinds = [classify(p) for p in all_picks]
    picks = [p for p, k in zip(all_picks, kinds) if k is None]
    n_all = len(all_picks) or 1
    settled = [p for p in picks if p["settled"]]
    clv = [p for p in picks if p["lag_clv"] is not None]
    raw = [float(p["raw_clv"]) for p in picks if p["raw_clv"] is not None]
    lag = [float(p["lag_clv"]) for p in clv]
    stakes = [float(p["buy_usdc"]) for p in settled]
    staked = sum(stakes)
    pnl = sum(float(p["pnl"]) for p in settled)
    shares = sum(float(p["buy_shares"]) for p in settled)
    # Effective number of settled bets for a stake-weighted result: a few huge bets count as a few tries.
    n_eff = staked ** 2 / sum(x * x for x in stakes) if staked else 0.0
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
    if kinds.count("refunded") >= 5 and kinds.count("refunded") / n_all >= 0.2:
        flags.append("refunds")  # informational: its refunded bets don't count, the rest is judged as usual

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

    raw_clv = _mean(raw)
    median_stake = statistics.median([float(p["buy_usdc"]) for p in picks]) if picks else None

    # Starting rating from the lifetime record before these 90 days, shrunk like results by its size (the 90 days'
    # effective number of bets, scaled up by how much more it traded before them).
    life_edge = 0.0
    proven = False
    if lifetime and lifetime[0] is not None and lifetime[1] and staked > 0 and shares > 0:
        life_pnl, life_vol = float(lifetime[0]), float(lifetime[1])
        pre_pnl, pre_vol = life_pnl - pnl, life_vol - staked
        if pre_vol > 0:
            m_life = n_eff * pre_vol / staked
            life_edge = 100 * pre_pnl / pre_vol * (staked / shares) * m_life / (m_life + config.RESULTS_K)
        proven = life_pnl > 0 and life_edge > 0

    excluded = bool(set(flags) & EXCLUDE_FLAGS)
    avg_bet = sum(float(p["buy_usdc"]) for p in clv) / n if n else 0.0
    # A big bettor short of MIN_SETTLED bets is judged on the sign of its CLV (see the module doc).
    big = not excluded and config.BIG_MIN_BETS <= n < config.MIN_SETTLED and avg_bet >= config.BIG_AVG_BET
    if big:
        flags.append("big_bettor")
    eligible = not excluded and (n >= config.MIN_SETTLED or big)
    beats = lag_clv > 0 if big else bool(se) and lag_clv > LUCK_Z * se
    if excluded:
        role = "excluded"
    elif not eligible:
        role = "thin"
    elif beats and pnl > 0:
        role = "tail"
    elif beats and proven:
        role = "light_tail"
    elif big:
        role = "thin"  # a big bettor that isn't a tail or hold yet: no verdict until 50 bets
    elif se and lag_clv < -LUCK_Z * se and pnl < 0 and raw_clv is not None and raw_clv < 0:
        role = "fade"
    else:
        role = "neutral"
    # A consistent winner (see the module doc); the rating, below, must come out above zero too.
    winner = (role in ("neutral", "thin") and len(settled) >= config.WINNER_MIN_SETTLED
              and wins >= config.WINNER_WIN_RATE * len(settled)
              and pnl >= config.WINNER_MIN_PNL and pnl >= config.WINNER_MIN_ROI * staked
              and statistics.median(float(p["avg_price"]) for p in settled) <= config.WINNER_MAX_PRICE
              and not (se and lag_clv < -LUCK_Z * se))

    shrunk_edge = lag_clv * n / (n + config.SHRINK_K) if lag_clv is not None else None
    results_edge = 100 * pnl / shares * n_eff / (n_eff + config.RESULTS_K) if shares > 0 else None
    if shrunk_edge is None:
        rating = None
    elif role == "fade":
        rating = shrunk_edge
    else:
        # Each part starts at the lifetime rating and moves toward the 90 days' figure as bets add up.
        clv_part = shrunk_edge + life_edge * config.SHRINK_K / (n + config.SHRINK_K)
        res_part = (results_edge or 0.0) + life_edge * config.RESULTS_K / (n_eff + config.RESULTS_K)
        rating = config.CLV_WEIGHT * clv_part + (1 - config.CLV_WEIGHT) * res_part
    if winner and rating is not None and rating > 0:
        role, eligible = "light_tail", True
        flags.append("consistent_winner")
    if rating is not None:
        for s, ps in sports.items():
            by_sport[s]["rating"] = round(_sport_rating(ps, role, rating, *(
                (clv_part, res_part) if role != "fade" else (None, None))), 4)

    return {
        "n_picks": len(all_picks), "n_settled": len(settled), "n_clv": n,
        "wins": wins, "losses": len(settled) - wins - pushes, "pushes": pushes,
        "staked": round(staked, 2), "pnl": round(pnl, 2),
        "roi": round(pnl / staked, 5) if staked else None,
        "units": round(pnl / median_stake, 2) if median_stake else None,
        "raw_clv": round(raw_clv, 4) if raw_clv is not None else None,
        "lag_clv": round(lag_clv, 4) if lag_clv is not None else None,
        "lag_clv_se": round(se, 4) if se is not None else None,
        "shrunk_edge": round(shrunk_edge, 4) if shrunk_edge is not None else None,
        "results_edge": round(results_edge, 4) if results_edge is not None else None,
        "rating": round(rating, 4) if rating is not None else None,
        "life_edge": round(life_edge, 4) if lifetime and lifetime[0] is not None else None,
        "median_stake": round(median_stake, 2) if median_stake is not None else None,
        "by_sport": by_sport, "flags": flags, "eligible": eligible, "role": role,
    }


def _toward(start: float, xs: list[float], k: float) -> float:
    """start moved toward the mean of xs by their number: start + (mean - start) x n / (n + k)."""
    return start + (sum(xs) / len(xs) - start) * len(xs) / (len(xs) + k) if xs else start


def _sport_rating(ps: list[dict], role: str, rating: float, clv_part: float | None,
                  res_part: float | None) -> float:
    """The wallet's rating for its picks in one sport (see the module doc)."""
    lag = [float(p["lag_clv"]) for p in ps if p["lag_clv"] is not None]
    if role == "fade":
        return _toward(rating, lag, config.SHRINK_K)
    per_share = [100 * float(p["pnl"]) / float(p["buy_shares"]) for p in ps
                 if p["settled"] and p["pnl"] is not None and float(p["buy_shares"] or 0) > 0]
    return (config.CLV_WEIGHT * _toward(clv_part, lag, config.SHRINK_K)
            + (1 - config.CLV_WEIGHT) * _toward(res_part, per_share, config.RESULTS_K))


def score_all(conn, day: date | None = None, wallets: list[str] | None = None) -> dict:
    """Score every wallet into scores for day (today by default). With wallets, only those are scored (a hand
    review) and older days are left alone."""
    day = day or date.today()
    picks = conn.execute(
        """SELECT s.wallet, t.condition_id, p.avg_price, p.buy_usdc, p.buy_shares, p.sell_shares, p.pnl,
                  p.payout, p.settled, p.raw_clv, p.lag_price, p.lag_clv, m.sport, m.market_type
           FROM picks p JOIN sources s ON s.id = p.wallet_id JOIN tokens t ON t.id = p.token
           JOIN markets m ON m.condition_id = t.condition_id
           WHERE p.buy_usdc >= %s
             -- the last LOOKBACK_DAYS only: older picks stay in the table until the nightly's retention drops them
             AND (m.game_start IS NULL OR m.game_start >= now() - make_interval(days => %s))
             AND (%s::text[] IS NULL OR s.wallet = ANY(%s::text[]))""",
        (config.MIN_PICK_USDC, config.LOOKBACK_DAYS, wallets, wallets)).fetchall()
    by_wallet = defaultdict(list)
    for p in picks:
        by_wallet[p["wallet"]].append(p)
    fills = {r["wallet"]: r for r in conn.execute(
        """SELECT s.wallet, sum(p.n_fills + p.inplay_fills) AS n, sum(p.inplay_fills) AS inplay
           FROM picks p JOIN sources s ON s.id = p.wallet_id
           WHERE %s::text[] IS NULL OR s.wallet = ANY(%s::text[]) GROUP BY s.wallet""", (wallets, wallets))}
    src = {r["wallet"]: r for r in conn.execute("SELECT wallet, sync_capped, heavy, lb_pnl, lb_vol FROM sources")}
    roles = defaultdict(int)
    params = []
    for w, ps in by_wallet.items():
        f = fills.get(w) or {"n": 0, "inplay": 0}
        info = src.get(w) or {"sync_capped": False, "heavy": False, "lb_pnl": None, "lb_vol": None}
        life = (info["lb_pnl"], info["lb_vol"]) if info["lb_pnl"] is not None else None
        s = score_wallet(ps, f["n"], f["inplay"], info["sync_capped"], info["heavy"], life)
        roles[s["role"]] += 1
        params.append({**s, "wallet": w, "day": day, "by_sport_j": Jsonb(s["by_sport"])})
    with conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO scores (wallet, day, n_picks, n_settled, n_clv, wins, losses, pushes, staked, pnl, roi,
                       units, raw_clv, lag_clv, lag_clv_se, shrunk_edge, results_edge, rating, life_edge,
                       median_stake, by_sport, flags, eligible, role)
                   VALUES (%(wallet)s, %(day)s, %(n_picks)s, %(n_settled)s, %(n_clv)s, %(wins)s, %(losses)s,
                       %(pushes)s, %(staked)s, %(pnl)s, %(roi)s, %(units)s, %(raw_clv)s, %(lag_clv)s,
                       %(lag_clv_se)s, %(shrunk_edge)s, %(results_edge)s, %(rating)s, %(life_edge)s,
                       %(median_stake)s, %(by_sport_j)s, %(flags)s, %(eligible)s, %(role)s)
                   ON CONFLICT (wallet, day) DO UPDATE SET
                       n_picks=EXCLUDED.n_picks, n_settled=EXCLUDED.n_settled, n_clv=EXCLUDED.n_clv,
                       wins=EXCLUDED.wins, losses=EXCLUDED.losses, pushes=EXCLUDED.pushes, staked=EXCLUDED.staked,
                       pnl=EXCLUDED.pnl, roi=EXCLUDED.roi, units=EXCLUDED.units, raw_clv=EXCLUDED.raw_clv,
                       lag_clv=EXCLUDED.lag_clv, lag_clv_se=EXCLUDED.lag_clv_se, shrunk_edge=EXCLUDED.shrunk_edge,
                       results_edge=EXCLUDED.results_edge, rating=EXCLUDED.rating, life_edge=EXCLUDED.life_edge,
                       median_stake=EXCLUDED.median_stake, by_sport=EXCLUDED.by_sport, flags=EXCLUDED.flags,
                       eligible=EXCLUDED.eligible, role=EXCLUDED.role""", params)
        # History: today's row for every wallet, older rows only for ranked wallets (90 days), so the table
        # grows by ~1 MB a day instead of ~9. A hand review scores a few wallets into the latest day: no pruning.
        if wallets is None:
            cur.execute("""DELETE FROM scores WHERE day < %s
                           AND (role NOT IN ('tail', 'light_tail', 'fade', 'neutral') OR day < %s::date - 90)""",
                        (day, day))
    conn.commit()
    return dict(roles)


LEADERBOARD_SQL = """
SELECT s.wallet, src.name, src.x_handle, s.role, s.n_clv, s.n_settled, s.wins, s.losses, s.pushes,
       s.staked, s.pnl, s.roi, s.units, s.raw_clv, s.lag_clv, s.lag_clv_se, s.shrunk_edge, s.results_edge,
       s.rating, s.life_edge, src.lb_pnl, s.median_stake, s.flags, s.by_sport
FROM scores s JOIN sources src USING (wallet)
WHERE s.day = (SELECT max(day) FROM scores)
ORDER BY CASE s.role WHEN 'tail' THEN 0 WHEN 'light_tail' THEN 1 WHEN 'fade' THEN 2 WHEN 'neutral' THEN 3
                     WHEN 'thin' THEN 4 ELSE 5 END,
         CASE WHEN s.role = 'fade' THEN s.rating END ASC NULLS LAST,
         s.rating DESC NULLS LAST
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
              round(s.units, 1) AS units, round(100 * s.roi, 1) AS roi_pct, round(s.raw_clv, 2) AS raw_clv,
              round(s.lag_clv, 2) AS lag_clv, round(s.lag_clv_se, 2) AS se, round(s.shrunk_edge, 2) AS shrunk,
              round(s.results_edge, 2) AS results, round(s.rating, 2) AS rating,
              round(s.life_edge, 2) AS life_start, round(src.lb_pnl::numeric) AS life_pnl,
              round(s.median_stake) AS med_stake"""
    out["top_tails"] = conn.execute(
        f"""SELECT {cols} FROM scores s JOIN sources src USING (wallet)
            WHERE s.day = {day} AND s.role = 'tail' ORDER BY s.rating DESC LIMIT 15""").fetchall()
    out["light_tails"] = conn.execute(
        f"""SELECT {cols} FROM scores s JOIN sources src USING (wallet)
            WHERE s.day = {day} AND s.role = 'light_tail' ORDER BY s.rating DESC LIMIT 15""").fetchall()
    out["top_fades"] = conn.execute(
        f"""SELECT {cols} FROM scores s JOIN sources src USING (wallet)
            WHERE s.day = {day} AND s.role = 'fade' ORDER BY s.rating ASC LIMIT 10""").fetchall()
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

