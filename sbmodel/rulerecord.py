"""How the bets of rule_picks are doing, and whether it is more than luck (read-only; python -m sbmodel rulerecord).

Bets on one game win and lose together, so every error here is clustered by game: a night of ten bets on one game is one
try, not ten. Three things are kept apart that one average hides:
  filled and never filled   the bets beat the close as a group, but the ones that fill are the ones the price moved
                            against; only the filled ones are money.
  the fill                  "touched" counts a buy as filled when the price traded down to it, "below" only when it
                            traded lower (rule_extras.filled_below). A real order lands between the two.
  the strict rule           the bets sbmodel/strict.py would keep, beside the ones it would drop: every side logged.

Everything but the strict rule's lines counts from the paper record's start (model_params.paper_start), like the pages.

The go-live test: at least GO_LIVE_GAMES games with a filled bet, and the filled bets' CLV above zero even at the bottom
of its 95% range. CLV is judged and not profit because it settles far sooner: the last line says how many filled bets it
would take for the profit alone to tell.
"""
from __future__ import annotations

import math
from collections import defaultdict

GO_LIVE_GAMES = 100

ROWS_SQL = """
SELECT r.token_id, r.verdict, r.check_code, r.game_key, r.my_price, r.close_price, r.clv, r.filled, r.payout, r.roi,
       r.stake, r.pnl, r.decided_at,
       r.decided_at >= to_timestamp(coalesce((SELECT value FROM model_params WHERE key = 'paper_start'), 0)) AS counts{extras}
FROM rule_picks r{join}
WHERE r.graded_at IS NOT NULL AND coalesce(r.payout, 0) <> 0.5 AND r.clv IS NOT NULL
ORDER BY r.decided_at, r.token_id
"""
EXTRAS = ", x.base_ok, x.strict_ok, x.filled_below, x.mid, x.bettor_first_at"


def clustered(xs: list[float], keys: list) -> tuple[float | None, float | None, int]:
    """(mean, its standard error with values of one key moving together, number of keys). No error under two keys."""
    if not xs:
        return None, None, 0
    mean = sum(xs) / len(xs)
    off = defaultdict(float)
    for x, k in zip(xs, keys):
        off[k] += x - mean
    g = len(off)
    if g < 2:
        return mean, None, g
    return mean, math.sqrt(g / (g - 1) * sum(v * v for v in off.values())) / len(xs), g


def bets_needed(edge: float, sd: float) -> int | None:
    """Bets for an average edge to stand two standard errors above zero, results having this spread."""
    return math.ceil((2 * sd / edge) ** 2) if edge > 0 else None


def line(rows: list[dict]) -> dict:
    keys = [r["game_key"] or r["token_id"] for r in rows]
    clv, clv_se, games = clustered([100 * float(r["clv"]) for r in rows], keys)
    done = [(100 * float(r["roi"]), k) for r, k in zip(rows, keys) if r["roi"] is not None]
    roi, roi_se, _ = clustered([x for x, _ in done], [k for _, k in done])
    return {"bets": len(rows), "games": games, "clv": clv, "clv_se": clv_se, "roi": roi, "roi_se": roi_se}


def go_live(filled: dict) -> tuple[bool, str]:
    if filled["games"] < GO_LIVE_GAMES:
        return False, f"not yet: {filled['games']} games with a filled bet, needs {GO_LIVE_GAMES}"
    low = filled["clv"] - 1.96 * filled["clv_se"]
    return low > 0, (f"{'passed' if low > 0 else 'failed'}: filled CLV is at least {low:+.2f}% with 95% confidence, "
                     "needs above 0")


def summary(rows: list[dict]) -> dict:
    """The groups of the report, by name, from graded rows of rule_picks (with rule_extras where there is any)."""
    since = [r for r in rows if r.get("counts", True)]
    bets = [r for r in since if r["verdict"] == "BET" and r["check_code"] != "cancelled"]
    known = [r for r in rows if r.get("strict_ok") is not None and r["base_ok"] and r["check_code"] != "cancelled"]
    filled = [r for r in bets if r["filled"]]
    out = {"bets, filled": line(filled), "bets, never filled": line([r for r in bets if r["filled"] is False]),
           "bets, traded below my price": line([r for r in bets if r.get("filled_below")]),
           "skips that would have filled": line([r for r in since if r["verdict"] == "SKIP" and r["filled"]])}
    for name, ok in (("strict keeps", True), ("strict drops", False)):
        side = [r for r in known if r["strict_ok"] is ok]
        out[f"{name}, filled"] = line([r for r in side if r["filled"]])
        out[f"{name}, traded below my price"] = line([r for r in side if r["filled_below"]])
        out[f"{name}, never filled"] = line([r for r in side if r["filled"] is False])
    return out


def print_record(conn) -> dict:
    there = conn.execute("SELECT to_regclass('public.rule_extras') IS NOT NULL AS ok").fetchone()["ok"]
    rows = conn.execute(ROWS_SQL.format(
        extras=EXTRAS if there else "", join=" LEFT JOIN rule_extras x ON x.token_id = r.token_id" if there else ""
    )).fetchall()
    conn.commit()
    out = summary(rows)
    rows = [r for r in rows if r["counts"]]

    def num(x, se):
        return "-" if x is None else f"{x:+.2f}" + (f" ±{1.96 * se:.2f}" if se is not None else "")
    print(f"{'':42}{'bets':>6}{'games':>7}  {'CLV %':>16}  {'ROI %':>16}   (± is the 95% range, by game)")
    for name, x in out.items():
        print(f"{name:42}{x['bets']:>6}{x['games']:>7}  {num(x['clv'], x['clv_se']):>16}  "
              f"{num(x['roi'], x['roi_se']):>16}")
    for name in ("bets, filled", "strict keeps, filled"):
        print(f"go-live test, {name}: {go_live(out[name])[1]}")
    waits = sorted((r["decided_at"] - r["bettor_first_at"]).total_seconds() / 60 for r in rows
                   if r.get("bettor_first_at") and r["verdict"] == "BET")
    if waits:
        print(f"decided after the bettor's first buy: {waits[len(waits) // 2]:.0f} minutes (median of {len(waits)} bets)")
    mids = [(100 * (float(r["close_price"]) - r["mid"]), r["game_key"] or r["token_id"]) for r in rows
            if r.get("mid") is not None and r["verdict"] == "BET"]
    if mids:
        m, se, _ = clustered([x for x, _ in mids], [k for _, k in mids])
        print(f"close less the midpoint when decided, every bet, filled or not: {num(m, se)} cents")
    rois = [float(r["roi"]) for r in rows if r["verdict"] == "BET" and r["filled"] and r["roi"] is not None]
    if len(rois) > 1:
        mean = sum(rois) / len(rois)
        sd = math.sqrt(sum((x - mean) ** 2 for x in rois) / (len(rois) - 1))
        print("filled bets needed for the profit alone to tell skill from luck: "
              + ", ".join(f"{bets_needed(e, sd):,} at a true edge of {100 * e:.0f}%" for e in (0.02, 0.05)))
    return out
