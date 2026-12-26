"""Hasan's bet rules (Dec 22): which tail bets to copy, at what price and for how much. They replace the card's
grading and sizing (its model chance, points, confidence score and quarter Kelly): Hasan adopted them on Dec 22, so
they decide the paper bets, the alerts and the results (dash.paper_bets). The old card goes on logging (paper_picks,
sbmodel/grading.py) only to compare the two; these rules' decisions are in rule_picks. Every number is worked out
here, in code.

Settings: a $10,000 bankroll and a $100 unit; a stake is 0.5 units or more, and a game takes 5 units ($500) at most,
all its bets together (3 until Dec 23, when Hasan raised it). Prices are chances, 0 to 1.

  CLV          a bet's no-vig closing price / its entry price - 1. Both sides of a Polymarket market trade on one
               book, so its close (the last price before the start, as the paper log reads it) carries no vig.
  bettor CLV   the bettor's average CLV in this sport and bet type (Polymarket's market type) over the 90 days we
               keep, times bets / (bets + 50).
  fair price   the bettor's entry (their average price on this side) x (1 + bettor CLV). No sharp book's price is
               read (ESPN's lines are a retail book's), so it is the bettor's alone.
  my price     the resting buy's price: the best bid in the side's CLOB order book, read as the side is decided.
               Makers pay no fee on Polymarket, so nothing is added (Hasan, Dec 22: resting buys stay).
  edge         fair price / my price - 1.
  confidence   the chance the bet beats the no-vig close at my price, not the chance it wins (Hasan, Dec 22): the
               gap is my price / the bettor's entry - 1; of the bettor's settled bets in this sport and bet type
               with a close (its past bets), the hits closed more than the gap above their entry (close / entry -
               1 > gap); confidence = 100 x (hits + 25) / (past bets + 50). With several tails on a side, the side
               takes the highest score, never a sum (they may copy each other). It never changes the stake.

A side is a BET only if a tail on it passes every check, in this order; the first one that fails decides a SKIP.
  numbers      nothing is missing, and my price was read less than a minute ago.
  record       20+ settled bets in this sport and bet type, with an average CLV above zero.
  past bets    50+ of them, or there is no confidence score (Hasan, Dec 22: 50, where his rules first said 100).
  confidence   the side's score is 50 or more (Dec 22: 50, where they first said 65).
  habits       no habit of betting both sides or of selling before the start: each on at most 10% of their markets
               or bets over the 90 days (selling a quarter of a position or more counts), and not holding both
               sides of this market.
  size         this bet is at least their usual (median) stake.
  edge         2% or more.
  price        my price isn't more than 3% below their entry: a drop that big usually means news. In the NBA it is
               looked up (Hasan, Dec 23): if the league's injury report shows no news against the side since the bettor
               first bought (sbmodel/nbanews.py), the drop alone doesn't stop the bet; if it does, or can't be read, the
               side is a SKIP.
  minimum      the stake is 0.5 units or more. It is never rounded up.
  game cap     5 units ($500) a game, BETs on it from earlier runs included (not the cancelled ones, below).
Those are his rules as he wrote them, which DEFAULTS keep. The backtest (sbmodel/rulecheck.py) was inconclusive on
Dec 22, and for the paper test Hasan chose its tuned cutoffs, set in model_params: 20 past bets, no confidence
minimum (the score is still worked out and logged), an edge above zero and a drop of up to 5%.

Stake = bankroll x (fair price - my price) / (1 - my price): full Kelly (Hasan, Dec 22, instead of the 0.25 in his
spec), rounded down to the dollar, with no other multiplier.

A resting buy waits for its price until the start. Every run first looks at the ones still waiting (check_open): one
the price has come down to is filled, and stays in the record. An NBA one that hasn't filled is cancelled once the
injury report shows news against it since it went in (Hasan, Dec 23: "yes apply that same rule to buys that haven't
filled yet"; Dec 26: "don't cancel bets for injury news that is in our favour like curry being available"), as news is
what brings a price down to a buy that is no longer worth it. News from before it went in was in the price it was
decided at. A cancelled buy has no P&L or CLV in the record, frees its stake
for the game's other bets and isn't bet again; its row keeps verdict BET, with check_code 'cancelled' and the news in
decided_by.

The strict rule (sbmodel/strict.py; on in the live settings since Dec 25, Hasan) adds five tests on the bettor after these. Every
side's answer to them is logged in rule_extras whether it is on or off, so the bets it would keep are set beside the ones
it would drop.

Our own price forecast (sbmodel/forecast.py) can have a say after all of these: with rule_forecast at 1 (0, off, until Hasan
turns it on), a side it is against, or has no call on, is a SKIP; the kinds of market it doesn't read (soccer's totals and spreads)
are decided without it. What it said is logged in rule_extras either way.

Several tails on one side count as one bet: each is checked (all but confidence, which is the side's), and when
more than one passes, the side takes the lowest fair price among them, the way the spec takes the lower of the
bettor's and a sharp book's price. A game's BETs share its 5 units in order of edge. Holds and fades never make a
bet; they are named on the side they hold.

Monthly, dash.rule_confidence groups every graded side with a score, BET or SKIP, by score (below 55, 55-64, 65-74,
75+) and sets each group's average score beside how often its sides beat the close at my price; a group of 100 or
more whose two differ by over 10 points is flagged.

Each side is logged once (rule_picks), BET or SKIP, with every number above and the tails behind it. A SKIP that
later passes is logged again as a BET, at the price then; a BET is left alone. Grading (grade) adds the close, CLV
at my price for both, and for a BET whether the resting buy filled, its ROI and P&L.
"""
from __future__ import annotations

import bisect
import logging
import math
import re
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb

from . import config
from . import grading as G
from . import strict as S
from .nbanews import Reports
from .scoring import classify

log = logging.getLogger(__name__)

# The settings, each overridden by a model_params row of the same key.
DEFAULTS = {
    "bankroll": 10_000.0,          # dollars
    "unit": 100.0,                 # dollars
    "rule_kelly_fraction": 1.0,    # full Kelly; the live setting is 0.25 since Dec 25 (Hasan)
    "rule_min_stake_units": 0.5,
    "rule_max_game_units": 5.0,    # Hasan, Dec 23: "change the max limit to $500 per game" (it was 3)
    "rule_min_bets": 20,           # settled bets in the sport and bet type
    "rule_prior_bets": 50,         # bettor CLV = average CLV x bets / (bets + this)
    "rule_min_edge_pct": 2.0,
    "rule_max_drop_pct": 3.0,      # my price at most this far below the bettor's entry
    "rule_max_price_age_s": 60,
    "rule_habit_max_pct": 10.0,    # both sides, or selling early, on more than this share of markets / bets
    "rule_conf_min_bets": 50,      # past bets needed for a confidence score (Hasan, Dec 22: 50, not 100)
    "rule_conf_min": 50.0,         # the side's score needed to bet (Hasan, Dec 22: 50, not 65)
    "rule_conf_prior_hits": 25,    # confidence = 100 x (hits + 25) / (past bets + 50)
    "rule_conf_prior_bets": 50,
    "rule_strict": 0,              # 1: the tests of sbmodel/strict.py decide the bets too
    "strict_min_z": 2.5,           # CLV a copier could get in this sport and bet type, in standard errors above zero (1.96 until
                                   # the 90-day hourly backtest, research/hourly)
    "strict_max_per_day": 20.0,    # bets a day; busier wallets are mostly bots
    "strict_max_both_pct": 5.0,    # both sides of a market, on at most this share of their markets
    "strict_min_hours": 0.0,       # hours left before the start; 0 is off (Hasan, Dec 25; the study's cutoff is 6)
    "strict_min_net_tails": 1,     # tails on this side less tails on the other
    "strict_expire_min": 0,        # with rule_strict on, an unfilled buy expires this many minutes before the start
    "rule_forecast": 0,            # 1: a BET also needs our own price forecast (sbmodel/forecast.py) not to be against it
    "rule_forecast_min": 0.0,      # cents the forecast must have the price move by the start, at least
    "rule_forecast_quiet": 50.0,   # minutes since the game last traded; longer, and the forecast says nothing
}
SOLD_EARLY = 0.25                  # a bet that sold this share of its shares or more before the start
WINDOW_HOURS = 36                  # sides decided: games starting in the next 36 hours, as on the card
TORONTO = ZoneInfo("America/Toronto")  # the clock in the words Hasan reads
TYPE_NAMES = {"moneyline": "moneyline", "spreads": "spread", "totals": "total", "child_moneyline": "map winner",
              "map_handicap": "map handicap", "both_teams_to_score": "both teams to score"}
# The checks in order; a SKIP's check is the first one its best tail failed (rule_picks.check_code).
CHECKS = ("numbers", "fresh", "record", "clv", "past_bets", "confidence", "both_sides", "sells", "both_here", "size",
          "edge", "price", "minimum", *S.CHECKS, "no_call", "call", "game_cap")


def settings(conn) -> dict:
    prm = dict(DEFAULTS)
    for r in conn.execute("SELECT key, value FROM model_params WHERE key = ANY(%s)", (list(DEFAULTS),)):
        prm[r["key"]] = float(r["value"])
    conn.commit()
    return prm


def game_key(event_title: str | None, game_start: str | None) -> str:
    """The card's game key (dash.sides_scored): the event without " - More Markets", and its start."""
    return re.sub(r"\s*-\s*More Markets$", "", event_title or "") + "|" + (game_start or "")


def label(sport: str | None, market_type: str | None) -> str:
    return f"{(sport or '?').upper()} {TYPE_NAMES.get(market_type or '', market_type or '?')}"


# ---- the bettors' records -------------------------------------------------------------------------------------

STATS_SQL = """
SELECT s.wallet, t.condition_id, t.token_id, m.sport, m.market_type, p.avg_price, p.buy_usdc, p.buy_shares,
       p.sell_shares, p.lag_price, p.close_price, p.payout, p.settled
FROM picks p JOIN sources s ON s.id = p.wallet_id JOIN tokens t ON t.id = p.token
JOIN markets m ON m.condition_id = t.condition_id
WHERE s.wallet = ANY(%s) AND p.buy_usdc >= %s
  AND (m.game_start IS NULL OR m.game_start >= now() - make_interval(days => %s))
"""


def bettor_stats(conn, wallets: list[str]) -> dict:
    """Each wallet's 90 days: per (sport, market type) the CLV of each of its settled bets with a close, sorted (the
    bets scoring counts: not flipped, not side markets, refunds or near-certain prices), and how often it bets both
    sides of a market or sells before the start (every pick)."""
    rows = conn.execute(STATS_SQL, (wallets, config.MIN_PICK_USDC, config.LOOKBACK_DAYS)).fetchall()
    conn.commit()
    by_wallet = defaultdict(list)
    for r in rows:
        by_wallet[r["wallet"]].append(r)
    return {w: stats_of(ps) for w, ps in by_wallet.items()}


def stats_of(ps: list[dict]) -> dict:
    """One wallet's record from its picks (bettor_stats; the backtest, sbmodel/rulecheck.py, passes the picks it had
    when a side was logged)."""
    record, copy = defaultdict(list), defaultdict(list)
    markets = defaultdict(set)
    sold = 0
    for p in ps:
        markets[p["condition_id"]].add(p["token_id"])
        buy = float(p["buy_shares"] or 0)
        if buy > 0 and float(p["sell_shares"] or 0) >= SOLD_EARLY * buy:
            sold += 1
        if classify(p) is None and p["settled"] and p["close_price"] is not None and (p["avg_price"] or 0) > 0:
            record[(p["sport"], p["market_type"])].append(float(p["close_price"]) / float(p["avg_price"]) - 1)
            # From the price 10 minutes after they bought: what a copier could get. A close at 1.5c or less, or 98.5c or
            # more, was read with the game under way, and one of them can carry a whole record.
            if p.get("lag_price") is not None and S.CLOSE_MIN < p["close_price"] < 1 - S.CLOSE_MIN:
                copy[(p["sport"], p["market_type"])].append(100 * (float(p["close_price"]) - float(p["lag_price"])))
    return {"record": {k: sorted(v) for k, v in record.items()},
            "copy_z": {k: S.z_score(v) for k, v in copy.items()}, "per_day": len(ps) / config.LOOKBACK_DAYS,
            "both_pct": 100 * sum(1 for t in markets.values() if len(t) > 1) / len(markets),
            "sold_pct": 100 * sold / len(ps)}


# ---- one side --------------------------------------------------------------------------------------------------

def kelly_stake(fair: float, price: float, prm: dict) -> int:
    """bankroll x fraction x (fair - price) / (1 - price), rounded down to the dollar (0 without an edge)."""
    if not (0 < price < 1) or fair <= price:
        return 0
    return int(math.floor(prm["bankroll"] * prm["rule_kelly_fraction"] * (fair - price) / (1 - price) + 1e-9))


def _num(v) -> float | None:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _said(news: dict) -> str:
    """The injury report's answer since the bettor bought (nbanews.Reports.news), in words."""
    if news.get("helps"):
        return f"the injury news since they bought helps the bet: {news['what']}"
    if news["news"] is False:
        return "no injury news on either team since they bought"
    return ("injury news since they bought: " if news["news"] else "") + news["what"]


def check_bettor(b: dict, st: dict | None, bid: float | None, price_at: float | None, both_here: bool,
                 prm: dict, now: float, news: dict | None = None, hours: float | None = None,
                 net_tails: int | None = None) -> dict:
    """One tail's bet on a side through the checks (see the module doc). b: its position (dash.positions_snap);
    st: its record (bettor_stats); bid and price_at: my price and when it was read (epoch seconds); news: what the
    NBA's injury report says since its first buy (nbanews.Reports.news), once it has been looked up; hours and
    net_tails: the hours left before the start and the tails for less those against (sbmodel/strict.py)."""
    sport, mtype = b.get("sport"), b.get("market_type")
    past = ((st or {}).get("record") or {}).get((sport, mtype)) or []
    n, avg = len(past), (sum(past) / len(past) if past else None)
    entry, stake, usual = _num(b.get("avg_price")), _num(b.get("stake")), _num(b.get("median_stake"))
    clv = avg * n / (n + prm["rule_prior_bets"]) if avg is not None else 0.0
    fair = entry * (1 + clv) if entry else None
    ok_bid = bid is not None and 0 < bid < 1
    edge = fair / bid - 1 if fair and ok_bid else None
    drop = bid / entry - 1 if entry and ok_bid else None
    kelly = kelly_stake(fair, bid, prm) if fair and ok_bid else None
    age = now - price_at if price_at is not None else None
    gap, hits, conf = confidence(past, entry, bid if ok_bid else None, prm)
    r = {"name": b.get("name"), "wallet": b.get("wallet"), "bets": n, "avg_clv": avg, "clv": clv, "entry": entry,
         "stake": stake, "usual": usual, "fair": fair, "edge": edge, "kelly": kelly, "gap": gap, "hits": hits,
         "confidence": conf, "both_pct": (st or {}).get("both_pct"), "sold_pct": (st or {}).get("sold_pct"), "note": None}
    minimum = prm["rule_min_stake_units"] * prm["unit"]
    habit = prm["rule_habit_max_pct"]
    where = label(sport, mtype)
    missing = [k for k, v in (("the bettor's price", entry), ("the bettor's stake", stake),
                              ("their usual size", usual), ("my price", bid if ok_bid else None),
                              ("the sport", sport), ("the bet type", mtype)) if v is None]
    if missing:
        code, why = "numbers", "missing " + ", ".join(missing)
    elif age is None or age >= prm["rule_max_price_age_s"]:
        code, why = "fresh", f"my price is {age:.0f} seconds old" if age is not None else "my price has no time"
    elif st is None:
        code, why = "numbers", "missing their record"
    elif n < prm["rule_min_bets"]:
        code, why = "record", f"{n} settled {where} bets, needs {prm['rule_min_bets']:.0f}"
    elif avg <= 0:
        code, why = "clv", f"CLV {100 * avg:+.1f}% on {n} {where} bets, not above zero"
    elif n < prm["rule_conf_min_bets"]:
        code, why = "past_bets", (f"{n} past {where} bets, needs {prm['rule_conf_min_bets']:.0f} for a confidence"
                                  " score")
    elif st["both_pct"] > habit:
        code, why = "both_sides", f"bets both sides of {st['both_pct']:.0f}% of their markets"
    elif st["sold_pct"] > habit:
        code, why = "sells", f"sells before the start on {st['sold_pct']:.0f}% of their bets"
    elif both_here:
        code, why = "both_here", "holds both sides of this market"
    elif stake < usual:
        code, why = "size", f"${stake:,.0f} bet, under their usual ${usual:,.0f}"
    elif edge < prm["rule_min_edge_pct"] / 100:
        code, why = "edge", f"edge {100 * edge:.1f}%, needs {prm['rule_min_edge_pct']:g}%"
    elif drop < -prm["rule_max_drop_pct"] / 100 and not (news and news["news"] is False):
        code, why = "price", f"my price is {-100 * drop:.1f}% below their entry" + (f", {_said(news)}" if news else "")
    elif kelly < minimum:
        code, why = "minimum", f"stake ${kelly}, under {prm['rule_min_stake_units']:g} units"
    else:
        code, why = None, None
        if drop < -prm["rule_max_drop_pct"] / 100:  # only no news let it through: say so
            r["note"] = f"my price is {-100 * drop:.1f}% below their entry, {_said(news)}"
    r["base_ok"] = code is None
    r["strict"] = S.check((st or {}), (sport, mtype), hours, net_tails, prm)
    if code is None and prm["rule_strict"] and r["strict"]["check"]:
        code, why = r["strict"]["check"], r["strict"]["fails"]
    r.update(check=code, fails=why, stage=CHECKS.index(code) if code else len(CHECKS))
    return r


def confidence(past: list[float], entry: float | None, price: float | None,
               prm: dict) -> tuple[float | None, int | None, float | None]:
    """(gap, hits, confidence) for a bet at price from a bettor whose entry was entry, from its past bets' CLVs
    (sorted): see the module doc. No score under rule_conf_min_bets past bets."""
    if not entry or price is None:
        return None, None, None
    gap = price / entry - 1
    hits = len(past) - bisect.bisect_right(past, gap)  # past bets whose CLV beat the gap
    if len(past) < prm["rule_conf_min_bets"]:
        return gap, hits, None
    return gap, hits, 100 * (hits + prm["rule_conf_prior_hits"]) / (len(past) + prm["rule_conf_prior_bets"])


def decide_side(results: list[dict], prm: dict) -> dict:
    """The side's decision from its tails' checks. Its confidence is the highest score among them. A BET needs that
    score at rule_conf_min or more and a tail passing every other check; the stake comes from the lowest fair price
    among the tails that pass. Otherwise a SKIP, decided by the first check that fails in order: the furthest tail's
    (then the highest fair price), or the side's confidence if that comes first."""
    scored = [r for r in results if r["confidence"] is not None]
    top = max(scored, key=lambda r: (r["confidence"], r["bets"], r["name"] or "")) if scored else None
    conf = top["confidence"] if top else None
    side = {"confidence": conf, "conf_by": top}
    conf_ok = conf is not None and conf >= prm["rule_conf_min"]
    passing = [r for r in results if r["check"] is None]
    if passing and conf_ok:
        pick = min(passing, key=lambda r: (r["fair"], -r["bets"], r["name"] or ""))
        note = f" ({pick['note']})" if pick.get("note") else ""
        return {**side, "verdict": "BET", "check": "passed", "decided_by": "every check passed" + note, "pick": pick,
                "stake": pick["kelly"]}
    pick = max(results, key=lambda r: (r["stage"], r["fair"] or 0, r["bets"], r["name"] or ""))
    if not conf_ok and pick["stage"] > CHECKS.index("confidence"):
        why = f"confidence {conf:.0f}, needs {prm['rule_conf_min']:.0f}"
        return {**side, "verdict": "SKIP", "check": "confidence", "decided_by": why, "pick": pick, "stake": 0}
    return {**side, "verdict": "SKIP", "check": pick["check"], "decided_by": pick["fails"], "pick": pick, "stake": 0}


def apply_forecast(conn, decisions: list[dict], calls, prm: dict) -> None:
    """With rule_forecast on, a BET our own price forecast is against, or has no call on, becomes a SKIP (sbmodel/forecast.py).
    calls: this scan's forecast, None if it failed; the rules then decide without it, as they do for the kinds of market it
    doesn't read, and the bet says so."""
    bets = [d for d in decisions if d["verdict"] == "BET"]
    if not prm["rule_forecast"] or not bets:
        return
    from .forecast import check, unread
    left_out = unread(conn, [d["first"]["condition_id"] for d in bets])
    for d in bets:
        if calls is None:
            d["decided_by"] += "; our forecast couldn't be read this scan"
            continue
        if d["first"]["condition_id"] in left_out:
            d["decided_by"] += "; our forecast doesn't read this kind of market"
            continue
        code, why = check(calls.side(d["token_id"]), prm)
        if code:
            d.update(verdict="SKIP", check=code, decided_by=why, stake=0)


def apply_game_cap(decisions: list[dict], placed: dict[str, float], prm: dict) -> None:
    """A game's BETs share its cap (5 units, less what earlier runs bet on it) in order of edge. One the cap cuts
    below the minimum stake is a SKIP."""
    cap = prm["rule_max_game_units"] * prm["unit"]
    minimum = prm["rule_min_stake_units"] * prm["unit"]
    by_game = defaultdict(list)
    for d in decisions:
        if d["verdict"] == "BET":
            by_game[d["game_key"]].append(d)
    for g, ds in by_game.items():
        room = cap - placed.get(g, 0.0)
        for d in sorted(ds, key=lambda d: (-d["pick"]["edge"], d["token_id"])):
            stake = int(min(d["stake"], math.floor(room + 1e-9)))
            if stake < minimum:
                left = max(0.0, room)
                d.update(verdict="SKIP", check="game_cap", stake=0,
                         decided_by=f"game cap: ${left:,.0f} of its {prm['rule_max_game_units']:g} units left")
                continue
            if stake < d["stake"]:
                d["decided_by"] += (f"; stake cut from ${d['stake']:,} to the {prm['rule_max_game_units']:g}-unit "
                                    "game cap")
            d["stake"] = stake
            room -= stake


def read_book(client, token_id: str) -> dict:
    """The side's best bid and ask from its CLOB order book, and when they were read."""
    book = client.book(token_id) or {}
    at = time.time()

    def levels(key):
        out = []
        for lv in book.get(key) or []:
            try:
                p, size = float(lv["price"]), float(lv["size"])
            except (KeyError, TypeError, ValueError):
                continue
            if 0 < p < 1 and size > 0:
                out.append(p)
        return out

    bids, asks = levels("bids"), levels("asks")
    return {"bid": max(bids) if bids else None, "ask": min(asks) if asks else None, "at": at}


# ---- a run -----------------------------------------------------------------------------------------------------

CANDIDATES_SQL = """
SELECT * FROM dash.positions_snap
WHERE game_start_ts > now() AND game_start_ts < now() + make_interval(hours => %s)
ORDER BY game_start_ts, condition_id, token_id, wallet
"""

INSERT_SQL = """
INSERT INTO rule_picks (token_id, condition_id, game_start, sport, event_title, question, market_type, line,
                        outcome, game_key, verdict, check_code, decided_by, decided_at, bettor, bettor_wallet,
                        bettor_bets, bettor_avg_clv, bettor_clv, bettor_price, bettor_stake, bettor_usual, my_price,
                        best_ask, price_at, price_age_s, fair_price, edge, kelly_stake, stake, backers, against,
                        confidence, confidence_by, conf_hits, conf_bets, gap)
VALUES (%(token_id)s, %(condition_id)s, %(game_start)s, %(sport)s, %(event_title)s, %(question)s, %(market_type)s,
        %(line)s, %(outcome)s, %(game_key)s, %(verdict)s, %(check)s, %(decided_by)s, %(decided_at)s, %(bettor)s,
        %(bettor_wallet)s, %(bettor_bets)s, %(bettor_avg_clv)s, %(bettor_clv)s, %(bettor_price)s, %(bettor_stake)s,
        %(bettor_usual)s, %(my_price)s, %(best_ask)s, %(price_at)s, %(price_age_s)s, %(fair_price)s, %(edge)s,
        %(kelly_stake)s, %(stake)s, %(backers)s, %(against)s, %(confidence)s, %(confidence_by)s, %(conf_hits)s,
        %(conf_bets)s, %(gap)s)
ON CONFLICT (token_id) DO UPDATE SET
    verdict = EXCLUDED.verdict, check_code = EXCLUDED.check_code, decided_by = EXCLUDED.decided_by,
    decided_at = EXCLUDED.decided_at, first_skip = rule_picks.decided_by, bettor = EXCLUDED.bettor,
    bettor_wallet = EXCLUDED.bettor_wallet, bettor_bets = EXCLUDED.bettor_bets,
    bettor_avg_clv = EXCLUDED.bettor_avg_clv, bettor_clv = EXCLUDED.bettor_clv,
    bettor_price = EXCLUDED.bettor_price, bettor_stake = EXCLUDED.bettor_stake,
    bettor_usual = EXCLUDED.bettor_usual, my_price = EXCLUDED.my_price, best_ask = EXCLUDED.best_ask,
    price_at = EXCLUDED.price_at, price_age_s = EXCLUDED.price_age_s, fair_price = EXCLUDED.fair_price,
    edge = EXCLUDED.edge, kelly_stake = EXCLUDED.kelly_stake, stake = EXCLUDED.stake, backers = EXCLUDED.backers,
    against = EXCLUDED.against, confidence = EXCLUDED.confidence, confidence_by = EXCLUDED.confidence_by,
    conf_hits = EXCLUDED.conf_hits, conf_bets = EXCLUDED.conf_bets, gap = EXCLUDED.gap,
    game_start = EXCLUDED.game_start, updated_at = now(),
    close_price = NULL, clv = NULL, filled = NULL, payout = NULL, roi = NULL, pnl = NULL
WHERE rule_picks.verdict = 'SKIP' AND EXCLUDED.verdict = 'BET' AND rule_picks.graded_at IS NULL
RETURNING token_id, (xmax = 0) AS inserted, verdict
"""


def _ts(epoch: float | None):
    return datetime.fromtimestamp(epoch, timezone.utc) if epoch is not None else None


FIRST_BUYS_SQL = """
SELECT s.wallet, t.token_id, p.first_at FROM picks p JOIN sources s ON s.id = p.wallet_id JOIN tokens t ON t.id = p.token
WHERE s.wallet = ANY(%s) AND t.token_id = ANY(%s)
"""


def news_on_drops(conn, reports, got: list[tuple], by_token: dict) -> dict[str, dict]:
    """The NBA sides only a price drop stops: token -> {tail: the injury news since its first buy}."""
    fell = {}
    for token, _, _, d, results in got:
        wallets = [r["wallet"] for r in results if r["check"] == "price"]
        if d["verdict"] == "SKIP" and wallets and by_token[token][0]["sport"] == "nba":
            fell[token] = wallets
    if not fell:
        return {}
    since = {(r["wallet"], r["token_id"]): r["first_at"] for r in conn.execute(
        FIRST_BUYS_SQL, (sorted({w for ws in fell.values() for w in ws}), sorted(fell)))}
    conn.commit()
    return {t: {w: reports.news(by_token[t][0]["event_title"], by_token[t][0]["game_start_ts"].timestamp(),
                                since.get((w, t)), time.time(), by_token[t][0]["outcome"]) for w in ws}
            for t, ws in fell.items()}


OPEN_SQL = """
SELECT token_id, condition_id, sport, event_title, outcome, game_start, decided_at, my_price FROM rule_picks
WHERE verdict = 'BET' AND filled IS NULL AND graded_at IS NULL AND game_start > now()
ORDER BY game_start, token_id
"""


def filled_yet(conn, client, r: dict, expire_s: int = 0) -> bool | None:
    """Whether an open resting buy has filled: the price has traded down to it since it went in (as grading tests it),
    or someone sells at it now, which catches the minutes the price history hasn't got yet. None if neither the
    prices nor the book can be read. A buy that expires before the start (expire_s) can't fill after that."""
    placed, now = int(r["decided_at"].timestamp()), int(time.time())
    ends = int(r["game_start"].timestamp()) - expire_s
    try:
        pts = G._side_history(conn, client, r["token_id"], r["condition_id"], placed - 60, min(now, ends))
        ask = read_book(client, r["token_id"])["ask"] if now < ends else None
    except Exception as e:
        log.warning("fill of %s: %s", r["token_id"], e)
        conn.rollback()
        return None
    touched = G.bid_filled(pts, placed, min(now, ends), r["my_price"])
    if touched or (ask is not None and ask <= r["my_price"] + 1e-9):
        return True
    return None if touched is None and ask is None else False


def check_open(conn, client, reports: Reports) -> dict:
    """The resting buys that wait for a fill. One that has filled is marked and stays in the record whatever comes
    next. An NBA one that hasn't is cancelled once there is injury news against it since it went in (Hasan, Dec 23; see
    the module doc); news in its favour leaves it alone. The report is read first and the fill last, so a buy that filled
    while the report was read isn't cancelled. A buy whose fill or news can't be read stays, until the next run."""
    out = Counter()
    rows = conn.execute(OPEN_SQL).fetchall()
    conn.commit()
    expire = S.expiries(conn, [r["token_id"] for r in rows])
    for r in rows:
        conn.commit()
        news = (reports.news(r["event_title"], r["game_start"].timestamp(), r["decided_at"].timestamp(), time.time(),
                             r["outcome"]) if r["sport"] == "nba" else None)
        filled = filled_yet(conn, client, r, expire.get(r["token_id"], 0))
        if filled is None:
            out["not read"] += 1
        elif filled:
            conn.execute("UPDATE rule_picks SET filled = true, updated_at = now() WHERE token_id = %s", (r["token_id"],))
            out["filled"] += 1
        elif news and news["news"]:
            at = datetime.now(TORONTO)
            conn.execute(
                """UPDATE rule_picks SET check_code = 'cancelled', filled = false, pnl = 0, updated_at = now(),
                          decided_by = decided_by || %s WHERE token_id = %s""",
                (f"; buy cancelled {at:%b} {at.day}, {at.hour % 12 or 12}:{at:%M %p}, not filled, injury news since it "
                 f"went in: {news['what']}", r["token_id"]))
            out["cancelled"] += 1
        else:
            out["resting"] += 1
            if news and news["news"] is None:
                out["news not read"] += 1
            elif news and news.get("helps"):
                out["news helps"] += 1
                log.info("kept, the injury news helps it: %s, %s: %s", r["event_title"], r["outcome"], news["what"])
        conn.commit()
    return dict(out)


def run(conn, client, reports: Reports | None = None, calls=None) -> dict:
    """Look at the open buys (check_open), then decide every side a tail holds in the next 36 hours (see the module
    doc) and log the decisions. calls: this scan's price forecast (forecast.Calls), None if there is none."""
    reports = reports or Reports()
    try:
        still_open = check_open(conn, client, reports)
    except Exception:
        conn.rollback()
        log.exception("open buys not checked this run")
        still_open = {"error": True}
    log.info("open buys: %s", still_open)
    return {**decide(conn, client, reports, calls), "open": still_open}


def decide(conn, client, reports: Reports, calls=None) -> dict:
    """Decide every side a tail holds in the next 36 hours (see the module doc) and log the decisions."""
    prm = settings(conn)
    rows = conn.execute(CANDIDATES_SQL, (WINDOW_HOURS,)).fetchall()
    conn.commit()
    tails = [r for r in rows if r["role"] == "tail"]
    if not tails:
        return {"sides": 0}
    tokens = sorted({r["token_id"] for r in tails})
    keys = sorted({game_key(r["event_title"], r["game_start"]) for r in tails})
    already = {r["token_id"] for r in conn.execute(
        "SELECT token_id FROM rule_picks WHERE verdict = 'BET' AND token_id = ANY(%s)", (tokens,))}
    placed = {r["game_key"]: float(r["staked"]) for r in conn.execute(
        """SELECT game_key, sum(stake) AS staked FROM rule_picks
           WHERE verdict = 'BET' AND check_code IS DISTINCT FROM 'cancelled' AND game_key = ANY(%s)
           GROUP BY game_key""", (keys,))}
    conn.commit()
    stats = bettor_stats(conn, sorted({r["wallet"] for r in tails}))

    held = defaultdict(set)              # (wallet, market) -> the sides it holds there
    for r in rows:
        held[(r["wallet"], r["condition_id"])].add(r["token_id"])
    by_token = defaultdict(list)
    for r in tails:
        by_token[r["token_id"]].append(r)
    others = defaultdict(list)           # market -> every tracked wallet on it, any role
    for r in rows:
        others[r["condition_id"]].append(r)
    net = S.net_tails(tails, stats, prm["rule_habit_max_pct"])
    todo = [t for t in tokens if t not in already]

    def one(token, news=None):
        try:
            book = read_book(client, token)
        except Exception as e:  # a book that can't be read is a missing number: the side is a SKIP
            log.warning("book %s: %s", token, e)
            book = {"bid": None, "ask": None, "at": None}
        now = time.time()
        results = [check_bettor(b, stats.get(b["wallet"]), book["bid"], book["at"],
                                len(held[(b["wallet"], b["condition_id"])]) > 1, prm, now,
                                (news or {}).get(b["wallet"]), (b["game_start_ts"].timestamp() - now) / 3600,
                                net(token, b["condition_id"])) for b in by_token[token]]
        return token, book, now, decide_side(results, prm), results

    with ThreadPoolExecutor(max_workers=config.WORKERS) as pool:
        got = list(pool.map(one, todo))
    # Reading the injury reports takes a while, so the sides they were read for are decided again at the price now.
    news = news_on_drops(conn, reports, got, by_token)
    got = [one(g[0], news[g[0]]) if g[0] in news else g for g in got]

    decisions = []
    for token, book, now, d, results in got:
        first = by_token[token][0]
        d.update(token_id=token, game_key=game_key(first["event_title"], first["game_start"]), book=book,
                 decided_at=now, results=results, first=first)
        decisions.append(d)
    apply_forecast(conn, decisions, calls, prm)
    apply_game_cap(decisions, placed, prm)
    if S.expiry_s(prm):
        for d in decisions:
            if d["verdict"] == "BET":
                d["decided_by"] += f"; the buy expires {prm['strict_expire_min']:.0f} minutes before the start"

    params = []
    for d in decisions:
        f, p, book = d["first"], d["pick"], d["book"]
        against = sorted({(o["name"] or "") + {"light_tail": " (hold)", "fade": " (fade)"}.get(o["role"], "")
                          for o in others[f["condition_id"]] if o["token_id"] != d["token_id"]})
        params.append({
            "token_id": d["token_id"], "condition_id": f["condition_id"], "game_start": f["game_start_ts"],
            "sport": f["sport"], "event_title": f["event_title"], "question": f["question"],
            "market_type": f["market_type"], "line": f["line"], "outcome": f["outcome"], "game_key": d["game_key"],
            "verdict": d["verdict"], "check": d["check"], "decided_by": d["decided_by"],
            "decided_at": _ts(d["decided_at"]), "bettor": p["name"], "bettor_wallet": p["wallet"],
            "bettor_bets": p["bets"], "bettor_avg_clv": p["avg_clv"], "bettor_clv": p["clv"],
            "bettor_price": p["entry"], "bettor_stake": p["stake"], "bettor_usual": p["usual"],
            "my_price": book["bid"], "best_ask": book["ask"], "price_at": _ts(book["at"]),
            "price_age_s": round(d["decided_at"] - book["at"], 1) if book["at"] is not None else None,
            "fair_price": p["fair"], "edge": p["edge"], "kelly_stake": p["kelly"], "stake": d["stake"],
            "backers": Jsonb([{k: r[k] for k in ("name", "wallet", "bets", "avg_clv", "clv", "entry", "stake",
                                                 "usual", "fair", "edge", "kelly", "gap", "hits", "confidence",
                                                 "both_pct", "sold_pct", "check", "fails")} for r in d["results"]]),
            "against": ", ".join(a for a in against if a) or None,
            "confidence": d["confidence"], "confidence_by": d["conf_by"]["name"] if d["conf_by"] else None,
            "conf_hits": d["conf_by"]["hits"] if d["conf_by"] else None,
            "conf_bets": d["conf_by"]["bets"] if d["conf_by"] else None,
            "gap": d["conf_by"]["gap"] if d["conf_by"] else p["gap"]})
    try:
        written = []
        with conn.cursor() as cur:       # all in one go: a round trip for each took a minute on a busy day
            if params:
                cur.executemany(INSERT_SQL, params, returning=True)
                while True:
                    written.extend(cur.fetchall())
                    if not cur.nextset():
                        break
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    S.log_extras(conn, decisions, {w["token_id"] for w in written}, S.expiry_s(prm))
    if calls is not None:
        from .forecast import log_calls
        log_calls(conn, calls, {w["token_id"] for w in written})
    out = {"sides": len(tokens), "decided": len(decisions), "already_bet": len(already),
           "bets": sum(1 for d in decisions if d["verdict"] == "BET"),
           "new_bets": sum(1 for w in written if w["verdict"] == "BET"),
           "new_skips": sum(1 for w in written if w["verdict"] == "SKIP"),
           "skips_by_check": dict(Counter(d["check"] for d in decisions if d["verdict"] == "SKIP"))}
    if news:
        out["nba_news"] = dict(Counter({True: "news", False: "no news", None: "not read"}[n["news"]]
                                       for ns in news.values() for n in ns.values()))
    log.info("rules: %s", out)
    return out


# ---- grading ---------------------------------------------------------------------------------------------------

def grade(conn, client) -> dict:
    """After the start: the close, CLV at my price for every side (BET or SKIP), and whether a resting buy there
    filled (the price traded down to it after it was decided and before the start, as the paper log tests it; for a
    SKIP, whether it would have); after the result, ROI at my price for every side and the P&L of the BETs that
    filled. A cancelled buy never filled, whatever the price did after. A SKIP with no close or result after
    SHADOW_DAYS is left ungraded; a BET is a bet until it has one. A game Polymarket moved later is graded at its new
    start; one it says started earlier, at that start, and a side decided after that start never filled."""
    rows = conn.execute(
        """SELECT r.*, m.game_start AS market_start FROM rule_picks r
           LEFT JOIN markets m ON m.condition_id = r.condition_id
           WHERE r.graded_at IS NULL AND r.game_start < now() - interval '5 minutes'
             AND (r.verdict = 'BET' OR r.game_start > now() - make_interval(days => %s))
           ORDER BY r.game_start, r.token_id""", (G.SHADOW_DAYS,)).fetchall()
    conn.commit()
    out = {"open": len(rows), "graded": 0, "filled": 0, "missed": 0, "moved": 0}
    if not rows:
        return out
    expire = S.expiries(conn, [r["token_id"] for r in rows])
    payouts = G._payouts(conn, [r["token_id"] for r in rows])
    for r in rows:
        start, moved = r["game_start"], r["market_start"]
        if moved is not None and moved > start + G.POSTPONED:
            conn.execute("""UPDATE rule_picks SET game_start = %s, close_price = NULL, clv = NULL,
                                   filled = CASE WHEN check_code = 'cancelled' THEN false END, payout = NULL,
                                   roi = NULL, pnl = CASE WHEN check_code = 'cancelled' THEN 0 END, updated_at = now()
                            WHERE token_id = %s""", (moved, r["token_id"]))
            conn.commit()
            out["moved"] += 1
            continue
        early = G.began_early(start, moved)
        if early:
            start = moved
        end, placed = int(start.timestamp()), int(r["decided_at"].timestamp())
        if early and placed >= end:       # decided in play, as we had a later start: there was no bet to make before the game
            conn.execute("""UPDATE rule_picks SET game_start = %s, close_price = NULL, clv = NULL, filled = false, roi = NULL,
                                   pnl = CASE WHEN verdict = 'BET' THEN 0 END, graded_at = now(), updated_at = now()
                            WHERE token_id = %s""", (start, r["token_id"]))
            conn.commit()
            out["in_play"] = out.get("in_play", 0) + 1
            continue
        try:
            pts = G._side_history(conn, client, r["token_id"], r["condition_id"], placed - 60, end)
        except Exception as e:
            log.warning("prices for %s: %s", r["token_id"], e)
            conn.rollback()
            continue
        close = G._close_of(pts, end)
        price = r["my_price"]
        in_play = (close is not None and price is not None and 0.10 <= price <= 0.90
                   and (close <= G.IN_PLAY_CLOSE or close >= 1 - G.IN_PLAY_CLOSE))
        below = None
        # check_open has marked the BETs that filled, and the cancelled ones, which never did. In a game that began before the
        # start we had, it may have seen the price of a game in play, so whether the buy filled is read again.
        filled = None if early and r["check_code"] != "cancelled" else r["filled"]
        # A SKIP's too, so the record sets the bets that filled beside the skips that would have.
        if close is not None and price is not None and r["check_code"] != "cancelled":
            last = end - expire.get(r["token_id"], 0)
            filled = bool(filled or G.bid_filled(pts, placed, last, price)) and not in_play
            below = filled and bool(G.bid_filled(pts, placed, last, price - G.tick(price)))
        if r["verdict"] == "BET" and filled is not None:
            out["filled" if filled else "missed"] += 1
        payout = payouts.get(r["token_id"])
        clv = round(close / price - 1, 5) if close is not None and price and not in_play else None
        raw_roi = payout / price - 1 if payout is not None and price else None
        roi = round(raw_roi, 5) if raw_roi is not None else None
        if r["verdict"] == "BET" and filled is not None:
            pnl = (round(float(r["stake"]) * raw_roi, 2) if filled and raw_roi is not None
                   else (0.0 if not filled else None))
        else:
            pnl = None
        done = close is not None and payout is not None
        conn.execute("""UPDATE rule_picks SET game_start = %s, close_price = %s, clv = %s, filled = %s, payout = %s,
                               roi = %s, pnl = %s, graded_at = CASE WHEN %s THEN now() END, updated_at = now()
                        WHERE token_id = %s""",
                     (start, close, clv, filled, payout, roi, pnl, done, r["token_id"]))
        conn.commit()
        if below is not None:
            S.log_fill_below(conn, r["token_id"], below)
        out["graded"] += done
    return out
