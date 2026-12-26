"""The strict rule: tests on top of Hasan's rules (sbmodel/rules.py), from the 100-idea study (research/hundred).

The study replayed his rules on every pre-game sports trade on Polymarket from July to December 13. A resting buy fills
most often when the price is about to go lower, and that costs the current rules about all of the bettors' edge. These
five tests keep the bets where the edge survives it. They were chosen on the games to October 31 alone and looked at once
on the games after:

  copyable    the bettor's CLV in this sport and bet type, measured from the price 10 minutes after they bought, is
              above zero by strict_min_z standard errors: 2.5, from 1.96 since the 90-day hourly backtest
              (research/hourly). The study's figures are for 1.96.
  busy        at most strict_max_per_day bets a day over the 90 days.
  both_often  both sides held in at most strict_max_both_pct of their markets.
  late        at least strict_min_hours hours left before the start. Off (0) since the day the rule went on: "Remove
              the 6 hour rule" (Hasan, Dec 25). The study's cutoff is 6; without it the replay takes about half as
              many bets again, at 0.1 to 0.2 cents less CLV a share, which is within its error.
  outvoted    more tails on this side than on the other, by strict_min_net_tails.

With rule_strict at 1 they decide the bets; strict_expire_min can also make an unfilled buy expire that many minutes before
the start (0, never: it helped on the later games only). With rule_strict at 0 they decide nothing. Either way rule_extras keeps each side's answer, with the midpoint, how long after the
bettor's first buy it was decided, and (once graded) whether the price traded below our buy, not just down to it. A buy
at the same price as others waits in line behind them, so that stricter fill is the pessimistic one.
"""
from __future__ import annotations

import logging
import math
import statistics
from collections import defaultdict

log = logging.getLogger(__name__)

CLOSE_MIN = 0.015  # a close nearer to 0 or 1 than this was read in play
CHECKS = ("copyable", "busy", "both_often", "late", "outvoted")

def z_score(xs: list[float]) -> float | None:
    """The mean in standard errors from zero; None under two values or with no spread."""
    if len(xs) < 2:
        return None
    sd = statistics.stdev(xs)
    return statistics.fmean(xs) / (sd / math.sqrt(len(xs))) if sd > 0 else None


def expiry_s(prm: dict) -> int:
    """How long before the start an unfilled buy expires, in seconds (0 with the strict rule off)."""
    return int(60 * prm["strict_expire_min"]) if prm["rule_strict"] else 0


def check(st: dict, cell: tuple, hours: float | None, net: int | None, prm: dict) -> dict:
    """A bettor's record (rules.stats_of) and side through the tests. A missing number fails its test."""
    z, day, both = (st.get("copy_z") or {}).get(cell), st.get("per_day"), st.get("both_pct")
    code = why = None
    if z is None or z <= prm["strict_min_z"]:
        code = "copyable"
        why = ("their CLV 10 minutes later " + (f"is {z:.1f} standard errors from zero" if z is not None else
               "can't be measured") + f", needs {prm['strict_min_z']:g}")
    elif day is None or day > prm["strict_max_per_day"]:
        code, why = "busy", f"{day or 0:.0f} bets a day, over {prm['strict_max_per_day']:g}"
    elif both is None or both > prm["strict_max_both_pct"]:
        code, why = "both_often", f"bets both sides of {both or 0:.0f}% of their markets"
    elif prm["strict_min_hours"] > 0 and (hours is None or hours < prm["strict_min_hours"]):
        code = "late"
        why = f"{hours or 0:.1f} hours before the start, needs {prm['strict_min_hours']:g}"
    elif net is None or net < prm["strict_min_net_tails"]:
        code, why = "outvoted", f"{net or 0:+d} tails for this side net of the other"
    return {"check": code, "fails": why, "copy_z": z, "per_day": day, "both_pct": both, "hours": hours, "net": net}


def net_tails(tails: list[dict], stats: dict, habit_pct: float):
    """A function (token, market) -> tails on the side less tails on the market's other sides. A tail counts for a side
    once its stake there is its usual size, and against one at any size; bettors with a both-sides habit don't count."""
    sides = defaultdict(lambda: (set(), set()))      # (market, token) -> (at their usual size, at any size)
    for b in tails:
        if (stats.get(b["wallet"]) or {}).get("both_pct", 100) > habit_pct:
            continue
        full, any_ = sides[(b["condition_id"], b["token_id"])]
        any_.add(b["wallet"])
        if b["stake"] is not None and b["median_stake"] is not None and b["stake"] >= b["median_stake"]:
            full.add(b["wallet"])
    against = defaultdict(lambda: defaultdict(set))
    for (market, token), (_, any_) in sides.items():
        against[market][token] = any_

    def net(token: str, market: str) -> int:
        other = set().union(*(w for t, w in against[market].items() if t != token)) if market in against else set()
        return len(sides[(market, token)][0] if (market, token) in sides else ()) - len(other)
    return net


FIRST_SQL = """
SELECT s.wallet, t.token_id, to_timestamp(p.first_at) AS at FROM picks p JOIN sources s ON s.id = p.wallet_id
JOIN tokens t ON t.id = p.token WHERE s.wallet = ANY(%s) AND t.token_id = ANY(%s)
"""

INSERT_SQL = """
INSERT INTO rule_extras (token_id, base_ok, strict_ok, strict_check, copy_z, per_day, both_pct, hours_left, net_tails,
                         mid, bettor_first_at, decided_at, expire_s)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, to_timestamp(%s), %s)
ON CONFLICT (token_id) DO UPDATE SET
    base_ok = EXCLUDED.base_ok, strict_ok = EXCLUDED.strict_ok, strict_check = EXCLUDED.strict_check,
    copy_z = EXCLUDED.copy_z, per_day = EXCLUDED.per_day, both_pct = EXCLUDED.both_pct,
    hours_left = EXCLUDED.hours_left, net_tails = EXCLUDED.net_tails, mid = EXCLUDED.mid,
    bettor_first_at = EXCLUDED.bettor_first_at, decided_at = EXCLUDED.decided_at,
    expire_s = EXCLUDED.expire_s, filled_below = NULL
"""


def verdict(results: list[dict]) -> tuple[bool, bool, dict]:
    """(a tail passes Hasan's rules, one also passes the strict tests, the tail whose strict numbers are kept)."""
    base = [r for r in results if r["base_ok"]]
    good = [r for r in base if r["strict"]["check"] is None]
    pool = good or base or results
    best = max(pool, key=lambda r: (CHECKS.index(r["strict"]["check"]) if r["strict"]["check"] else len(CHECKS),
                                    r["strict"]["copy_z"] or -99))
    return bool(base), bool(good), best


def log_extras(conn, decisions: list[dict], written: set[str], expire_s: int = 0) -> int:
    """Keep the strict answer for the sides just written to rule_picks. An error here (the table isn't there until the
    first nightly after the update) is logged and the run goes on; the bets are already saved."""
    todo = [(d, *verdict(d["results"])) for d in decisions if d["token_id"] in written]
    if not todo:
        return 0
    try:
        first = {(r["wallet"], r["token_id"]): r["at"] for r in conn.execute(
            FIRST_SQL, (sorted({b["wallet"] for _, _, _, b in todo}), sorted(d["token_id"] for d, *_ in todo)))}
        rows = []
        for d, base, good, b in todo:
            s, bid, ask = b["strict"], d["book"]["bid"], d["book"]["ask"]
            rows.append((
                d["token_id"], base, good, s["check"], s["copy_z"], s["per_day"], s["both_pct"], s["hours"], s["net"],
                (bid + ask) / 2 if bid is not None and ask is not None else None,
                first.get((b["wallet"], d["token_id"])), d["decided_at"],
                expire_s if d["verdict"] == "BET" else 0))
        with conn.cursor() as cur:
            cur.executemany(INSERT_SQL, rows)
        conn.commit()
        return len(todo)
    except Exception:
        conn.rollback()
        log.exception("strict answers not logged this run")
        return 0


def expiries(conn, tokens: list[str]) -> dict[str, int]:
    """token -> how many seconds before the start its buy expires; empty if the table can't be read."""
    try:
        got = {r["token_id"]: r["expire_s"] for r in conn.execute(
            "SELECT token_id, expire_s FROM rule_extras WHERE expire_s > 0 AND token_id = ANY(%s)", (tokens,))}
        conn.commit()
        return got
    except Exception as e:
        conn.rollback()
        log.warning("expiries not read: %s", e)
        return {}


def log_fill_below(conn, token_id: str, below: bool | None) -> None:
    """Whether the price traded below our buy, once the side is graded (never stops the grading)."""
    try:
        conn.execute("UPDATE rule_extras SET filled_below = %s WHERE token_id = %s", (below, token_id))
        conn.commit()
    except Exception as e:
        conn.rollback()
        log.warning("strict fill of %s: %s", token_id, e)
