"""Writes RESULTS.md: every idea of PLAN.md with its verdict, its numbers (from results/*.json) and what was found."""

import json
import pathlib
import re

import numpy as np
from scipy.stats import norm

HERE = pathlib.Path(__file__).resolve().parent
RULE = {11, 15, 20, 23, 39, 47}  # in the strict rule (sbmodel/strict.py)
BUILT = {
    85: "Closed: the public API roles can't read or change the tables. Row-level security is off on most of them, so "
    "that rests on permissions alone.",
    90: "Built. Each graded side keeps whether the price traded below our buy (rule_extras.filled_below).",
    91: "Built. The midpoint at the decision is kept (rule_extras.mid).",
    92: "Built. The bettor's first buy is kept beside our decision (rule_extras.bettor_first_at).",
    94: "Built, in `python -m sbmodel rulerecord`. Live so far: every bet averages +1.7% CLV, the filled ones -0.5%.",
    95: "Built, in the same report.",
    96: "Built, in the same report: about 10,000 filled bets to prove a 2% edge from profit alone, 1,600 for 5%.",
    97: "Built, in the same report: 100 games, and CLV above zero at the bottom of its 95% range.",
    98: "Built. The strict rule's answer is logged on every side whether it decides or not.",
    99: "Built. On 1,279 real records the live code and the replay gave the same answer on every one. The first run "
    "found 13 that differed, from closes read in play; the live code now leaves those out.",
    100: "Built: `run.sh`.",
}
SAID = {
    1: "Tails the tracker doesn't follow do at least as well as the ones it does.",
    6: "Helped in the check period only.",
    9: "Strong in the check period, weak in tuning. It overlaps idea 11, which was steadier.",
    10: "Median or trimmed averages: no steady gain.",
    11: "The largest steady gain of any test on the bettor.",
    20: "50 a day was the best setting on tuning; 20 a day did as well and went into the rule.",
    25: "Keep the check: bets under a tail's usual size are worse.",
    26: "Betting against losers loses.",
    32: "The clearest trap: the best-looking idea on tuning, worse than nothing afterwards.",
    35: "Small sample; not used.",
    40: "Real, but once the strict rule is on it only cuts the number of bets.",
    42: "Buying at the ask costs about 1.2 cents a share. Resting is right.",
    44: "Better CLV on the few that fill, but no better profit.",
    47: "Helps most where fills are counted generously; an hour is used, since the best setting only won by noise.",
    52: "Too few bets in the check period to judge.",
    55: "Too few bets in the check period to judge.",
    57: "No effect here: a fall of 2 cents has already filled the buy.",
    59: "The biggest unknown in the whole study. Counting a touch as a fill gives +0.3 to +0.4 cents; needing a trade "
    "below our price gives -0.6 to -0.5.",
    64: "About as good as the simple rule. The close lands about 37% of the way from the midpoint to the bettor's price.",
    66: "Return on stakes at full, half and quarter Kelly: +0.3%, -0.2%, +0.2% in tuning and +0.2%, +1.6%, +2.0% in "
    "check. Largest loss from a peak, check: $10,600, $4,900, $2,500. Quarter Kelly fits the edge that is really there.",
    67: "Flat $100 stakes returned +0.8% and +2.7%, against +0.3% and +0.2% at full Kelly.",
    68: "A $100 or $300 cap: return no better in both periods.",
    69: "$500 per bettor a day: CLV of the money staked rose from +0.27 to +0.43 cents and from +0.56 to +0.72, but not "
    "the return in both.",
    70: "$2,000 a day leaves too few bets, and lost 6% in tuning.",
    71: "No steady gain.",
    72: "Bets that fill get about a quarter of the edge the rules claim, at best. That is the case for quarter Kelly.",
    81: "The close is well calibrated, so CLV is a fair yardstick.",
    83: "Looked like the best idea of all (+26% return). At prices that really traded it made nothing: the gain came "
    "from out-of-date quotes. Rejected.",
    84: "The top 2% looked best on tuning and is too few bets to judge.",
    93: "Looks useful; left out because it didn't clear the bar.",
}
SIZING = {
    52: "UNCLEAR",
    55: "UNCLEAR",
    57: "UNCLEAR",
    66: "MAYBE",
    67: "MAYBE",
    69: "MAYBE",
    72: "LEARNED",
}  # judged by hand


def verdicts():
    rows = []
    for f in ("r1", "r2", "r3", "r4", "r5f", "r7"):
        x = json.load(open(HERE / "results" / f"{f}.json"))
        rows += x["R"] if isinstance(x, dict) else x
    t = [r["res"][r["best"]]["check"]["thru"]["t"] for r in rows]
    p = np.array([norm.sf(x if x == x else -9) for x in t])
    s = np.sort(p)
    ok = np.where(s <= 0.10 * np.arange(1, len(p) + 1) / len(p))[0]
    cut = s[ok[-1]] if len(ok) else 0
    out = {}
    for r, pp in zip(rows, p):
        a, b = (r["res"][r["best"]][k]["thru"]["d"] for k in ("tune", "check"))
        v = "HELPED" if a > 0 and b > 0 and pp <= cut else ("MAYBE" if a > 0 and b > 0 else "NO")
        out.setdefault(int(r["id"]), (v, a, b))  # an idea's first row is the one named in the plan
    out[83] = ("NO", *out[83][1:])
    return out


def main():
    got = verdicts()
    plan = re.findall(r"^(\d+)\. (.+)$", (HERE / "PLAN.md").read_text(), re.M)
    lines, count = [], {}
    for n, title in ((int(a), b) for a, b in plan if "**" not in b):
        if n < 1 or title.startswith(("games Jul", "errors are", "an idea")):
            continue
        v, a, b = got.get(n, (None, None, None))
        v = "BUILT" if n in BUILT else SIZING.get(n, v or "NO")
        if n in (59, 81):
            v = "LEARNED"
        num = "" if a is None or a != a or b != b else f"{a:+.2f} / {b:+.2f}"
        note = BUILT.get(n) or SAID.get(n, "")
        count[v] = count.get(v, 0) + 1
        lines.append(f"| {n} | {title} | {v} | {num} | {'yes' if n in RULE else ''} | {note} |")
    head = (HERE / "RESULTS_head.md").read_text()
    (HERE / "RESULTS.md").write_text(
        head
        + "\n| # | Idea | Verdict | Gain, tuning / check | In the strict rule | Note |\n| --- | --- | --- | --- | --- | --- |\n"
        + "\n".join(lines)
        + "\n"
    )
    print(len(lines), count)


main()
