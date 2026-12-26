"""The backtest of Hasan's rules (sbmodel/rules.py) on the paper log, read-only (Hasan, Dec 22: "Backtest the new
rules on my bet log before using them live").

Every side the old card logged (paper_picks: the bets it took and the sides it only watched) is decided again by
the new rules, as they would have decided it when it was logged, from what was known then:
  the tails      the tracked wallets backing the side at that moment, with their stake and average price then (the
                 log's drivers). Holds and fades never make a bet; a tail also on the other side holds both.
  their records  their bets whose games started in the 90 days before it: CLV per sport and bet type, the habits
                 (both sides, selling early) and their usual (median) stake. A bet's close is known once its game
                 starts, so nothing from later is used.
  my price       the best bid when the side was logged: the price a resting buy joins, what Hasan could get, never
                 the bettor's. It is the paper log's for its resting bets and the shadow log's (the same run's read)
                 for every other side. It was read in that run, so it counts as fresh.
  the fill       whether the price traded down to that bid after it was logged and before the start (the paper log
                 for its resting bets, the shadow log for the rest). A resting buy that never filled is no bet: it
                 has no stake, CLV or P&L in the record, and is counted apart.
  the result     CLV = close / my price - 1, ROI = payout / my price - 1, P&L = stake x ROI.
A side with no bid or fill on record, no close or result yet, a close read in play or a market refunded at 50/50
is left out.

The log is split by when each side was logged: the oldest 70% tunes the cutoffs (past bets, confidence, edge and the
price drop; the rest are Hasan's as he wrote them) and the newest 30% tests them once. The tuned cutoffs are the ones
whose filled bets beat the filled skips on average CLV by the most for the noise (Welch's t), taking at least 20
filled bets. Approval (Hasan's rule): in the test set, the filled bets beat the filled skips on average CLV, with 50
or more bets there; with fewer it is inconclusive, and the rules keep being tested on paper.

The old card's bets are graded at their own entry and stake: the ask plus the fee before Dec 14, the bid after, a
resting buy counted only if it filled. Skips have no stake, so their ROI and drawdown are at a flat unit ($100).
"""
from __future__ import annotations

import bisect
import json
import math
import statistics
from collections import Counter, defaultdict
from datetime import timedelta
from itertools import product

from . import config
from . import rules as R
from .scoring import classify

TRAIN_SHARE = 0.7
MIN_TRAIN_BETS = 20      # filled bets the tuned cutoffs must take in the oldest 70%
MIN_TEST_BETS = 50       # Hasan: fewer bets than this in the test set is inconclusive
FLAT = 100.0             # a skip's stake for its ROI and drawdown: one unit
IN_PLAY_CLOSE = 0.02     # as grading: a close this near 0 or 1, for a side logged between 10c and 90c, was in play
GRID = {                 # the cutoffs tuned, around Hasan's (50 past bets, a score of 50, a 2% edge, a 3% drop)
    "rule_conf_min_bets": (20, 50, 100),
    "rule_conf_min": (0, 50, 55, 60, 65),
    "rule_min_edge_pct": (0, 1, 2, 3, 5),
    "rule_max_drop_pct": (3, 5, 10),
}
NAMED = {  # Hasan's cutoffs as he wrote them, and his first spec's; the live ones are model_params' (since Dec 22, the
           # tuned cutoffs he chose for the paper test)
    "hasan": {"rule_conf_min_bets": 50, "rule_conf_min": 50, "rule_min_edge_pct": 2, "rule_max_drop_pct": 3},
    "first_spec": {"rule_conf_min_bets": 100, "rule_conf_min": 65, "rule_min_edge_pct": 2, "rule_max_drop_pct": 3},
}

LOG_SQL = """
SELECT p.token_id, p.condition_id, p.logged_at, p.game_start, p.sport, p.market_type, p.event_title, p.outcome,
       p.game_key, p.is_pick, p.stake, p.entry, p.cost, p.bid, p.filled, p.mid, p.close_price, p.payout, p.drivers,
       s.bid AS shadow_bid, s.bid_filled AS shadow_filled, s.close_price AS shadow_close
FROM paper_picks p
LEFT JOIN LATERAL (
    SELECT c.bid, c.bid_filled, c.close_price FROM card_shadow c
    WHERE c.token_id = p.token_id AND c.run_at BETWEEN p.logged_at - interval '15 minutes'
                                                    AND p.logged_at + interval '15 minutes'
    ORDER BY abs(extract(epoch FROM c.run_at - p.logged_at)) LIMIT 1) s ON true
ORDER BY p.logged_at, p.token_id
"""

PICKS_SQL = """
SELECT s.wallet, t.condition_id, t.token_id, m.sport, m.market_type, m.game_start, p.avg_price, p.buy_usdc,
       p.buy_shares, p.sell_shares, p.lag_price, p.close_price, p.payout, p.settled
FROM picks p JOIN sources s ON s.id = p.wallet_id JOIN tokens t ON t.id = p.token
JOIN markets m ON m.condition_id = t.condition_id
WHERE s.wallet = ANY(%s) AND p.buy_usdc >= %s AND m.game_start >= %s AND m.game_start < %s
ORDER BY m.game_start
"""


def _f(v) -> float | None:
    return None if v is None else float(v)


def _sides(conn) -> tuple[list[dict], Counter, int]:
    """The logged sides the backtest can judge, oldest first, each with my price, the fill and the result; why the
    rest were left out; and how many were logged."""
    rows = conn.execute(LOG_SQL).fetchall()
    conn.commit()
    out, left = [], Counter()
    for r in rows:
        if r["entry"] == "bid" and r["is_pick"]:   # a resting bet: its own bid and fill
            price, filled = _f(r["bid"]), r["filled"]
        elif r["shadow_bid"] is not None:
            price, filled = _f(r["shadow_bid"]), r["shadow_filled"]
        else:
            price, filled = _f(r["bid"]), None
        close = _f(r["close_price"]) if r["close_price"] is not None else _f(r["shadow_close"])
        payout = _f(r["payout"])
        mid = _f(r["mid"]) or price
        if price is None or not 0 < price < 1:
            left["no bid on record"] += 1
        elif close is None or payout is None:
            left["not graded yet"] += 1
        elif filled is None:
            left["no fill on record"] += 1
        elif 0.10 <= mid <= 0.90 and (close <= IN_PLAY_CLOSE or close >= 1 - IN_PLAY_CLOSE):
            left["close read in play"] += 1
        elif payout == 0.5:
            left["refunded at 50/50"] += 1
        else:
            out.append({**r, "price": price, "fill": bool(filled), "close": close, "payout_": payout,
                        "key": r["game_key"] or R.game_key(r["event_title"], str(r["game_start"]))})
    return out, left, len(rows)


class Records:
    """Each tail's bets in order of game start, to read its record as of any moment."""

    def __init__(self, conn, wallets: list[str], start, end):
        rows = conn.execute(PICKS_SQL, (wallets, config.MIN_PICK_USDC, start, end)).fetchall()
        conn.commit()
        self.bets = defaultdict(list)
        for r in rows:
            self.bets[r["wallet"]].append(r)
        self.starts = {w: [p["game_start"] for p in ps] for w, ps in self.bets.items()}
        self.seen = {}

    def as_of(self, wallet: str, t) -> tuple[dict | None, float | None]:
        """(its record, as rules.bettor_stats gives it, and its usual stake) from the bets whose games started in
        the 90 days before t."""
        if (wallet, t) not in self.seen:
            starts = self.starts.get(wallet) or []
            lo = bisect.bisect_left(starts, t - timedelta(days=config.LOOKBACK_DAYS))
            window = (self.bets.get(wallet) or [])[lo:bisect.bisect_left(starts, t)]
            kept = [float(p["buy_usdc"]) for p in window if classify(p) is None]
            self.seen[(wallet, t)] = (R.stats_of(window) if window else None,
                                      statistics.median(kept) if kept else None)
        return self.seen[(wallet, t)]


def _tails(side: dict, recs: Records) -> list[tuple[dict, dict | None, bool]]:
    """The side's tails as the rules read them: (its bet, its record then, whether it held both sides)."""
    drivers = side["drivers"] or []
    other = {d.get("wallet") for d in drivers if d.get("side") == "against"}
    out = []
    for d in drivers:
        if d.get("role") != "tail" or d.get("side") != "for":
            continue
        st, usual = recs.as_of(d.get("wallet"), side["logged_at"])
        out.append(({"name": d.get("name"), "wallet": d.get("wallet"), "sport": side["sport"],
                     "market_type": side["market_type"], "avg_price": d.get("avg_price"), "stake": d.get("stake"),
                     "median_stake": usual}, st, d.get("wallet") in other))
    return out


def replay(sides: list[dict], tails: list[list], prm: dict, adjust=None) -> list[dict]:
    """Every side decided in the order it was logged, the sides logged together sharing their games' cap as one run
    does, and earlier BETs on a game counting against it. `adjust(side, result)`, if given, changes each tail's checked
    bet before the side is decided (research/oddsportal.py)."""
    placed = defaultdict(float)
    out, batch = [], []

    def flush():
        R.apply_game_cap(batch, placed, prm)
        for d in batch:
            if d["verdict"] == "BET":
                placed[d["game_key"]] += d["stake"]
        out.extend(batch)
        batch.clear()

    for s, ts in zip(sides, tails):
        if batch and batch[-1]["logged_at"] != s["logged_at"]:
            flush()
        if ts:
            results = [R.check_bettor(b, st, s["price"], 0.0, both, prm, 0.0) for b, st, both in ts]
            if adjust:
                results = [adjust(s, r) for r in results]
            d = R.decide_side(results, prm)
        else:
            d = {"verdict": "SKIP", "check": "no_tail", "decided_by": "no tail backs it", "pick": None, "stake": 0,
                 "confidence": None}
        batch.append({**d, "token_id": s["token_id"], "game_key": s["key"], "logged_at": s["logged_at"]})
    if batch:
        flush()
    return out


def _clv(s: dict) -> float:
    return s["close"] / s["price"] - 1


def _roi(s: dict) -> float:
    return s["payout_"] / s["price"] - 1


def summary(items: list[tuple[float, float, float, object, str]], unfilled: int = 0) -> dict:
    """Bets, average stake, average CLV, ROI and the biggest drawdown (the deepest fall of the running P&L from its
    high, in order of game start) of (stake, CLV, ROI, game start, token) bets."""
    n = len(items)
    out = {"bets": n, "never_filled": unfilled}
    if not n:
        return out
    staked = sum(i[0] for i in items)
    run = peak = dd = 0.0
    for stake, _, roi, _, _ in sorted(items, key=lambda i: (i[3], i[4])):
        run += stake * roi
        peak = max(peak, run)
        dd = max(dd, peak - run)
    clvs = [i[1] for i in items]
    out.update(avg_stake=round(staked / n, 2), avg_clv_pct=round(100 * statistics.fmean(clvs), 2),
               clv_se_pct=round(100 * statistics.stdev(clvs) / math.sqrt(n), 2) if n > 1 else None,
               roi_pct=round(100 * run / staked, 2) if staked else None, pnl=round(run, 2),
               max_drawdown=round(dd, 2))
    return out


def welch(a: list[float], b: list[float]) -> float | None:
    """Welch's t for mean(a) > mean(b)."""
    if len(a) < 2 or len(b) < 2:
        return None
    se = math.sqrt(statistics.variance(a) / len(a) + statistics.variance(b) / len(b))
    return (statistics.fmean(a) - statistics.fmean(b)) / se if se > 0 else None


def judge(sides: list[dict], decided: list[dict]) -> dict:
    """The new rules' filled bets and their filled skips (at a flat unit), and the old card's bets, on these sides."""
    bets, skips, old = [], [], []
    unfilled = old_unfilled = 0
    for s, d in zip(sides, decided):
        clv, roi = _clv(s), _roi(s)
        if d["verdict"] == "BET":
            if s["fill"]:
                bets.append((float(d["stake"]), clv, roi, s["game_start"], s["token_id"]))
            else:
                unfilled += 1
        elif s["fill"]:
            skips.append((FLAT, clv, roi, s["game_start"], s["token_id"]))
        if s["is_pick"] and (s["stake"] or 0) > 0:          # the old card's bet, at its own entry
            if s["entry"] == "bid":
                if not s["filled"]:
                    old_unfilled += 1
                    continue
                entry = float(s["bid"])
            else:
                entry = float(s["cost"])
            old.append((float(s["stake"]), s["close"] / entry - 1, s["payout_"] / entry - 1, s["game_start"],
                        s["token_id"]))
    return {"old": summary(old, old_unfilled), "new": summary(bets, unfilled), "skips": summary(skips),
            "t": welch([b[1] for b in bets], [k[1] for k in skips])}


def counts(decided: list[dict], sides: list[dict]) -> dict:
    bets = [(d, s) for d, s in zip(decided, sides) if d["verdict"] == "BET"]
    return {"bet": len(bets), "filled": sum(1 for _, s in bets if s["fill"]),
            "skips_by_check": dict(Counter(d["check"] for d in decided if d["verdict"] == "SKIP").most_common())}


def backtest(conn) -> dict:
    sides, left, logged = _sides(conn)
    out = {"logged": logged, "used": len(sides), "left_out": dict(left.most_common())}
    if len(sides) < 10:
        return {**out, "verdict": "INCONCLUSIVE", "why": "too few logged sides to judge"}
    wallets = sorted({d.get("wallet") for s in sides for d in (s["drivers"] or []) if d.get("wallet")})
    first, last = sides[0]["logged_at"], sides[-1]["logged_at"]
    recs = Records(conn, wallets, first - timedelta(days=config.LOOKBACK_DAYS), last)
    tails = [_tails(s, recs) for s in sides]
    base = R.settings(conn)

    cut = int(len(sides) * TRAIN_SHARE)          # at a run's edge, so a run's sides stay together
    while 0 < cut < len(sides) and sides[cut]["logged_at"] == sides[cut - 1]["logged_at"]:
        cut += 1
    split = {"train": (0, cut), "test": (cut, len(sides))}
    out["split"] = {k: {"sides": b - a, "from": str(sides[a]["logged_at"]), "to": str(sides[b - 1]["logged_at"])}
                    for k, (a, b) in split.items() if b > a}

    def part(decided, name):
        a, b = split[name]
        return judge(sides[a:b], decided[a:b])

    best = None
    for combo in product(*GRID.values()):
        cuts = dict(zip(GRID, combo))
        tr = part(replay(sides, tails, {**base, **cuts}), "train")
        if tr["new"]["bets"] < MIN_TRAIN_BETS or tr["t"] is None:
            continue
        rank = (tr["t"], tr["new"]["bets"])
        if best is None or rank > best[0]:
            best = (rank, cuts, tr)
    current = {k: base[k] for k in GRID}
    tuned = best[1] if best else current
    out["cutoffs"] = {"current": current, "tuned": tuned, "tuned_from_train": best is not None}

    decided = replay(sides, tails, {**base, **tuned})
    out["train"] = part(decided, "train")
    out["test"] = part(decided, "test") if split["test"][1] > split["test"][0] else None
    for name, cuts in NAMED.items():
        dn = replay(sides, tails, {**base, **cuts})
        out[name] = {"whole": counts(dn, sides), "test": part(dn, "test") if out["test"] else None}
    out["tuned_counts"] = counts(decided, sides)

    test = out["test"]
    if not test or test["new"]["bets"] < MIN_TEST_BETS:
        n = test["new"]["bets"] if test else 0
        out["verdict"], out["why"] = "INCONCLUSIVE", f"{n} filled bets in the test set, fewer than {MIN_TEST_BETS}"
    elif not test["skips"]["bets"]:
        out["verdict"], out["why"] = "INCONCLUSIVE", "no skips in the test set to compare with"
    elif test["new"]["avg_clv_pct"] > test["skips"]["avg_clv_pct"]:
        out["verdict"], out["why"] = "APPROVE", "the bets beat the skips on CLV in the test set"
    else:
        out["verdict"], out["why"] = "DON'T APPROVE", "the bets didn't beat the skips on CLV in the test set"
    return out


def drops_by_news(conn, reports) -> dict[str, list[tuple[dict, dict]]]:
    """The log's NBA sides that the live rules bet, and those only the price drop stopped, split by what the injury
    report said when they were logged (nbanews): news since the bettor's first buy, none, or not read. Each is
    (the side, its deciding tail's numbers)."""
    sides = [s for s in _sides(conn)[0] if s["sport"] == "nba"]
    wallets = sorted({d.get("wallet") for s in sides for d in (s["drivers"] or []) if d.get("wallet")})
    out = defaultdict(list)
    if not wallets:
        return out
    recs = Records(conn, wallets, sides[0]["logged_at"] - timedelta(days=config.LOOKBACK_DAYS), sides[-1]["logged_at"])
    since = {(r["wallet"], r["token_id"]): r["first_at"] for r in conn.execute(
        R.FIRST_BUYS_SQL, (wallets, [s["token_id"] for s in sides]))}
    conn.commit()
    prm = R.settings(conn)
    for s in sides:
        results = [R.check_bettor(b, st, s["price"], 0.0, both, prm, 0.0) for b, st, both in _tails(s, recs)]
        if not results:
            continue
        d = R.decide_side(results, prm)
        if d["verdict"] == "BET":
            out["bet"].append((s, d["pick"]))
        elif d["check"] == "price":
            n = reports.news(s["event_title"], s["game_start"].timestamp(),
                             since.get((d["pick"]["wallet"], s["token_id"])), s["logged_at"].timestamp(), s["outcome"])
            out[{True: "news", False: "no news", None: "not read"}[n["news"]]].append(({**s, "what": n["what"]}, d["pick"]))
    return out


def _row(label: str, s: dict | None) -> str:
    if not s or not s.get("bets"):
        return f"  {label:<34} {0:>5} {s.get('never_filled', 0) if s else 0:>9}"
    return (f"  {label:<34} {s['bets']:>5} {s['never_filled']:>9} {s['avg_stake']:>10.0f} {s['avg_clv_pct']:>+8.2f}%"
            f" (±{s['clv_se_pct'] or 0:.2f}) {s['roi_pct']:>+7.1f}% {s['pnl']:>+9.0f} {s['max_drawdown']:>9.0f}")


def print_backtest(r: dict) -> None:
    print("RULECHECK " + json.dumps(r, default=str))
    print(f"logged {r['logged']}, used {r['used']}, left out {r['left_out']}")
    if "split" not in r:
        print(f"verdict: {r['verdict']} ({r['why']})")
        return
    for k, v in r["split"].items():
        print(f"{k}: {v['sides']} sides, {v['from'][:16]} to {v['to'][:16]}")
    print(f"cutoffs: live {r['cutoffs']['current']}; tuned on the oldest 70% {r['cutoffs']['tuned']}")
    head = f"  {'':<34} {'bets':>5} {'unfilled':>9} {'avg stake':>10} {'avg CLV':>9} {'(± se)':>8} {'ROI':>8}" \
           f" {'P&L':>9} {'drawdown':>9}"
    for name in ("train", "test"):
        p = r.get(name)
        if not p:
            continue
        print(f"{name}:\n{head}")
        print(_row("old card", p["old"]))
        print(_row("new rules, tuned", p["new"]))
        print(_row("new rules' skips ($100 flat)", p["skips"]))
        if name == "test":
            for key, label in (("hasan", "new rules, Hasan's cutoffs"), ("first_spec", "new rules, 100 bets / 65")):
                if r[key]["test"]:
                    print(_row(label, r[key]["test"]["new"]))
                    print(_row("  their skips ($100 flat)", r[key]["test"]["skips"]))
    for key, label in (("hasan", "Hasan's cutoffs (50 / 50)"), ("first_spec", "first spec (100 / 65)"),
                       ("tuned_counts", "tuned")):
        c = r[key]["whole"] if key != "tuned_counts" else r[key]
        print(f"whole log, {label}: {c['bet']} BET ({c['filled']} filled), skips by check {c['skips_by_check']}")
    print(f"verdict: {r['verdict']} ({r['why']})")
