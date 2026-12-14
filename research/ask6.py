"""Ask 6 (14 Dec): what to add to the model, or remove from it, to turn the live rule's backtest ROI positive.

The live rule (push 1, bet when the model's chance beats the ask plus the fee by 2 points) returned -6.8% (+-10.4%)
over 131 bets in the walk-forward replay. Every change below is judged on that same replay (the final model's cards,
research/paired.py's cache, the 75 runs from 27 Sep with a fitted push), on two bet sets and two measures:

  bet sets   margin 0: the live rule's bets with no margin (1,373: the larger sample, where effects can be seen)
             margin 2: the live rule's bets (131)
  measures   roi       realized profit over stake, flat stakes, at settlement
             xroi      the ROI the closing price implies: close / cost - 1, the CLV view in ROI units. If the close is a
                       fair price it has the same mean as the realized ROI, with about a quarter of the noise
  halves     days 1-60 and 61-90 (split at 10 Nov, as in asks 1 to 5). A change counts as supported only if it helps
             both halves; a change picked from the same 90 days still needs new data before money follows it.

  segments   both measures by sport, market type, price, hours to the start, tails behind the side, wallets
             against it, and push size
  filters    each "remove" rule fixed before looking (FILTERS): bets kept, the change in both measures with a
             game-clustered bootstrap, and the change in each half
  selection  sports cut by a rule fixed in advance (CLV after the fee below zero over 20+ margin-0 bets on days 1-60),
             judged only on days 61-90: does picking sports from past data work out of sample?
  adds       other margins; the bet rule at push 0.5; a fade veto (skip a side the fades hold); the live rule's bets
             priced at the bid with no fee, as if a resting order always filled (an upper bound: no adverse selection)
  packages   the filters that held up, together: picked after reading the filter table, so in-sample
  wallets    re-walked variants: light tails at 0, no conviction weighting, only the 30, 20, 15 or 10 best-rated tails

python -m research.ask6  ->  research/results/ask6.json (walks come from research/cache/, made by research.paired
and, for the wallet variants, on first use)
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from .ask5 import p_of
from .card import half_spread
from .paired import CACHE, compare
from .pricecheck import run_rule, walk_beta
from .report1 import SPLIT, sport_group
from .wf import FINAL

RES = Path(__file__).resolve().parent / "results"
ESPORTS = {"cs2", "lol", "dota2", "val"}
B = 4000

# "Remove" rules, fixed before the segment tables were read. Each returns True for the bets it drops.
FILTERS = {
    "drop NFL": lambda b: b["sport"] == "nfl",
    "drop NFL, Champions League, NHL": lambda b: b["sport"].isin(["nfl", "ucl", "nhl"]),
    "drop esports": lambda b: b["sport"].isin(ESPORTS),
    "drop college basketball (2c spreads)": lambda b: b["sport"].isin(["cbb", "cwbb"]),
    "drop totals": lambda b: b["market_type"] == "totals",
    "drop spreads": lambda b: b["market_type"] == "spreads",
    "moneylines only": lambda b: b["market_type"] != "moneyline",
    "drop longshots (price under 35c)": lambda b: b["mid"] < 0.35,
    "drop favourites (price over 65c)": lambda b: b["mid"] > 0.65,
    "drop bets more than 24 h out": lambda b: b["hours"] > 24,
    "drop bets under 3 h out": lambda b: b["hours"] < 3,
    "need 2+ tails behind the side": lambda b: b["tails_for"] < 2,
    "skip when any rated wallet is against": lambda b: b["n_against"] > 0,
    "skip when a top-20 tail is against": lambda b: b["sharp_against"].astype(bool),
}

WALLET_VARIANTS = {
    "light tails at 0 (now 0.5)": ("final_light0", {**FINAL, "light_weight": 0.0}),
    "no conviction weighting (stake vs usual)": ("final_noconv", {**FINAL, "conviction": False}),
    "only the 30 best-rated tails": ("final_top30", {**FINAL, "max_tail_rank": 30}),
    "only the 20 best-rated tails": ("final_top20", {**FINAL, "max_tail_rank": 20}),
    "only the 15 best-rated tails": ("final_top15", {**FINAL, "max_tail_rank": 15}),
    "only the 10 best-rated tails": ("final_top10", {**FINAL, "max_tail_rank": 10}),
}


def r(v, d=3):
    return None if v is None or (isinstance(v, float) and not math.isfinite(v)) else round(float(v), d)


def cards_of(name: str, prm: dict) -> pd.DataFrame:
    f = CACHE / f"cards_{name}.pkl"
    if f.exists():
        return pd.read_pickle(f)
    from .paired import Walks
    return Walks().get(name, prm)


def prep(cards: pd.DataFrame, k: float = 1.0) -> pd.DataFrame:
    """The final model's card at each run with a fitted push (walk_beta's mask), the live chance at push k."""
    c = walk_beta(cards, "outcome")
    c = c[c["beta"].notna()].copy()
    c["p_fit"] = p_of(c["mid"], c["S"], k)
    c["clv_cost"] = 100 * (c["close"] - c["cost"])
    c["xroi"] = c["close"] / c["cost"] - 1
    c["game"] = c["gs"].astype(str) + c["sport"].astype(str)
    c["hours"] = (c["gs"] - c["T"]) / 3600
    c["sport_g"] = c["sport"].map(sport_group)
    return c


def cl_mean(x, g) -> tuple[float | None, float | None]:
    """Mean and its game-clustered standard error."""
    x = np.asarray(x, float)
    ok = np.isfinite(x)
    x, g = x[ok], np.asarray(g)[ok]
    n = len(x)
    if n == 0:
        return None, None
    m = float(x.mean())
    s = pd.Series(x - m).groupby(g).sum()
    G = len(s)
    if G < 2:
        return m, None
    return m, float(math.sqrt((s ** 2).sum() * G / (G - 1)) / n)


def stats(b: pd.DataFrame) -> dict:
    res = b[b["payout"].notna()]
    roi, roi_se = cl_mean(res["profit"], res["game"])
    x, x_se = cl_mean(b["xroi"], b["game"])
    clv, clv_se = cl_mean(b["clv_cost"], b["game"])
    return {"bets": len(b), "roi_pct": r(None if roi is None else 100 * roi, 2),
            "roi_se": r(None if roi_se is None else 100 * roi_se, 2),
            "xroi_pct": r(None if x is None else 100 * x, 2), "xroi_se": r(None if x_se is None else 100 * x_se, 2),
            "clv_after_fee_pts": r(clv, 2), "clv_after_fee_se": r(clv_se, 2),
            "avg_price": r(b["mid"].mean() if len(b) else None, 3)}


def halves(b: pd.DataFrame) -> dict:
    return {"days_1_60": b[b["T"] < SPLIT], "days_61_90": b[b["T"] >= SPLIT]}


def boot_diff(base: pd.DataFrame, kept: pd.DataFrame, col: str, seed: int = 11) -> tuple[float | None, float | None]:
    """Change in the mean of col from base to kept (kept is a subset, or another rule's bets on the same games), with
    a game-clustered Poisson bootstrap."""
    a = base[np.isfinite(base[col])]
    k = kept[np.isfinite(kept[col])]
    if len(a) == 0 or len(k) == 0:
        return None, None
    ga = a.groupby("game")[col].agg(["sum", "size"])
    gk = k.groupby("game")[col].agg(["sum", "size"])
    G = ga.index.union(gk.index)
    ga, gk = ga.reindex(G, fill_value=0.0), gk.reindex(G, fill_value=0.0)
    W = np.random.default_rng(seed).poisson(1.0, size=(B, len(G))).astype(float)
    with np.errstate(invalid="ignore", divide="ignore"):
        d = (W @ gk["sum"].values) / (W @ gk["size"].values) - (W @ ga["sum"].values) / (W @ ga["size"].values)
    d = d[np.isfinite(d)]
    point = k[col].mean() - a[col].mean()
    return float(point), float(d.std()) if len(d) > 1 else None


def change(base: pd.DataFrame, kept: pd.DataFrame) -> dict:
    """Bets kept and the change in roi and xroi (percentage points), overall and in each half."""
    out = {"bets": len(kept), "of": len(base)}
    for col, name in (("profit", "roi"), ("xroi", "xroi")):
        d, se = boot_diff(base.assign(profit=base["profit"]), kept, col)
        out[f"d_{name}_pct"], out[f"d_{name}_se"] = r(None if d is None else 100 * d, 2), r(
            None if se is None else 100 * se, 2)
    for h, bh in halves(base).items():
        kh = kept[kept["T"] < SPLIT] if h == "days_1_60" else kept[kept["T"] >= SPLIT]
        d, _ = boot_diff(bh, kh, "xroi")
        dr, _ = boot_diff(bh, kh, "profit")
        out[f"d_xroi_pct_{h}"] = r(None if d is None else 100 * d, 2)
        out[f"d_roi_pct_{h}"] = r(None if dr is None else 100 * dr, 2)
        out[f"bets_{h}"] = len(kh)
    a, b_ = out.get("d_xroi_pct_days_1_60"), out.get("d_xroi_pct_days_61_90")
    out["helps_both_halves"] = bool(a is not None and b_ is not None and a > 0 and b_ > 0)
    out["after"] = stats(kept)
    return out


def segments(b: pd.DataFrame) -> dict:
    price = pd.cut(b["mid"], [0, 0.35, 0.45, 0.55, 0.65, 1.0], labels=["<35c", "35-45c", "45-55c", "55-65c", ">65c"])
    hours = pd.cut(b["hours"], [0, 3, 8, 16, 24, 37], labels=["0.5-3h", "3-8h", "8-16h", "16-24h", "24-36h"])
    tails = pd.cut(b["tails_for"], [-1, 0, 1, 2, 99], labels=["0", "1", "2", "3+"])
    against = pd.cut(b["n_against"], [-1, 0, 1, 999], labels=["0", "1", "2+"])
    push = pd.cut(b["S"].abs(), [0, 0.05, 0.1, 0.2, 9], labels=["<0.05", "0.05-0.1", "0.1-0.2", ">0.2"])
    keys = {"sport": b["sport_g"], "market_type": b["market_type"], "price": price, "hours_to_start": hours,
            "tails_behind": tails, "wallets_against": against, "push": push}
    out = {}
    for name, key in keys.items():
        rows = {}
        for k, g in b.groupby(key, observed=True):
            row = stats(g)
            for h, gh in halves(g).items():
                s = stats(gh)
                row[f"xroi_pct_{h}"], row[f"bets_{h}"] = s["xroi_pct"], s["bets"]
            rows[str(k)] = row
        out[name] = rows
    return out


def sport_selection(c: pd.DataFrame, min_bets: int = 20) -> dict:
    """Cut every sport whose margin-0 bets on days 1-60 had CLV after the fee below zero (20+ bets), then judge the
    cut on days 61-90 only, at both margins."""
    b0 = run_rule(c, 0.0)
    early = b0[b0["T"] < SPLIT]
    g = early.groupby("sport_g")["clv_cost"].agg(["mean", "size"])
    cut = sorted(g[(g["size"] >= min_bets) & (g["mean"] < 0)].index)
    out = {"rule": f"cut a sport if its margin-0 bets on days 1-60 had CLV after the fee < 0 over {min_bets}+ bets",
           "cut": cut, "kept": sorted(g[~g.index.isin(cut)].index)}
    for m in (0.0, 2.0):
        late = run_rule(c, m)
        late = late[late["T"] >= SPLIT]
        out[f"margin_{m:g}_days_61_90"] = {"before": stats(late),
                                           "change": change(late, late[~late["sport_g"].isin(cut)])}
    return out


def fade_veto(c: pd.DataFrame) -> pd.Series:
    """True for sides the fades hold (their push on the side is negative), from the fades-only walk."""
    f = cards_of("fades_only_w06_sport", {})
    f = f[["T", "condition_id", "outcome_index", "s_raw"]].rename(columns={"s_raw": "fade_s"})
    j = c[["T", "condition_id", "outcome_index"]].merge(f, on=["T", "condition_id", "outcome_index"], how="left")
    return pd.Series((j["fade_s"].fillna(0) < 0).values, index=c.index)


def at_bid(b: pd.DataFrame) -> pd.DataFrame:
    """The same bets bought at the bid with no fee, as if a resting order always filled at once: an upper bound,
    since it ignores the orders that never fill and the fills that come only when the price falls."""
    hs = np.array([half_spread(s, t) for s, t in zip(b["sport"], b["market_type"])])
    cost = np.maximum(0.01, b["mid"] - hs)
    return b.assign(cost=cost, clv_cost=100 * (b["close"] - cost), xroi=b["close"] / cost - 1,
                    profit=b["payout"] / cost - 1)


PACKAGES = {  # chosen after reading the filter table, so in-sample: they need new data before money follows them
    "drop spreads + fade veto": ("spreads", "veto"),
    "drop spreads + fade veto + drop esports": ("spreads", "veto", "esports"),
    "drop spreads + fade veto + drop esports + drop longshots": ("spreads", "veto", "esports", "longshots"),
}
PARTS = {"spreads": lambda b: b["market_type"] == "spreads", "veto": lambda b: b["fade_holds"],
         "esports": lambda b: b["sport"].isin(ESPORTS), "longshots": lambda b: b["mid"] < 0.35}


def drop_parts(b: pd.DataFrame, parts) -> pd.DataFrame:
    drop = np.zeros(len(b), bool)
    for k in parts:
        drop |= PARTS[k](b).values.astype(bool)
    return b[~drop]


def line_move_by_type(c: pd.DataFrame, bets: pd.DataFrame) -> dict:
    """Why a market type loses: the price move toward the pushed side from our run to the close (before costs), on
    the bets and on every side the card pushed, and what the bets paid over the mid."""
    from .signal import one_side
    s = one_side(c)
    out = {}
    for mt, g in bets.groupby("market_type"):
        lm, lse = cl_mean(g["clv_mid"], g["game"])
        out[mt] = {"bets": len(g), "line_move_pts": r(lm, 2), "line_move_se": r(lse, 2),
                   "cost_over_mid_pts": r(100 * (g["cost"] - g["mid"]).mean(), 2)}
    for mt, g in s.groupby("market_type"):
        lm, lse = cl_mean(g["clv_mid"], g["game"])
        out.setdefault(mt, {}).update({"all_pushed_sides": len(g), "all_sides_line_move_pts": r(lm, 2),
                                       "all_sides_line_move_se": r(lse, 2)})
        for h, gh in halves(g).items():
            out[mt][f"all_sides_line_move_pts_{h}"] = r(cl_mean(gh["clv_mid"], gh["game"])[0], 2)
    return out


def main():
    cards = cards_of("no_fades_w06_sport", FINAL)
    c = prep(cards)
    c["fade_holds"] = fade_veto(c)
    out = {"runs": int(c["T"].nunique()), "first_run": pd.Timestamp(c["T"].min(), unit="s", tz="UTC").isoformat()}
    base = {m: run_rule(c, m) for m in (0.0, 2.0)}
    out["base"] = {f"margin_{m:g}": {"all": stats(b), **{h: stats(x) for h, x in halves(b).items()}}
                   for m, b in base.items()}
    # Markets listed before Polymarket's sports taker fee (late Sep to early Nov) charged none, so the rule took more
    # of them; every market pays the fee now.
    out["base_by_fee"] = {f"margin_{m:g}": {("no taker fee" if k else "taker fee"): stats(g)
                                           for k, g in b.groupby(b["fee_rate"] == 0)} for m, b in base.items()}
    out["segments"] = {f"margin_{m:g}": segments(b) for m, b in base.items()}

    # Remove rules, each on its own.
    out["filters"] = {name: {f"margin_{m:g}": change(b, b[~f(b)]) for m, b in base.items()}
                      for name, f in FILTERS.items()}
    out["filters"]["fade veto: skip sides the fades hold"] = {
        f"margin_{m:g}": change(b, b[~b["fade_holds"]]) for m, b in base.items()}
    out["sport_selection_out_of_sample"] = sport_selection(c)

    out["why_spreads"] = line_move_by_type(c, base[0.0])
    out["packages_in_sample"] = {name: {f"margin_{m:g}": change(b, drop_parts(b, parts)) for m, b in base.items()}
                                 for name, parts in PACKAGES.items()}

    # Add rules.
    adds = {}
    for m in (0.0, 1.0, 1.5, 3.0):
        b = run_rule(c, m)
        adds[f"margin {m:g} instead of 2"] = {"all": stats(b), **{h: stats(x) for h, x in halves(b).items()}}
    half_push = c.assign(p_fit=p_of(c["mid"], c["S"], 0.5))
    for m in (0.0, 0.5, 1.0):
        b = run_rule(half_push, m)
        adds[f"push 0.5 in the bet rule, margin {m:g}"] = {"all": stats(b),
                                                            **{h: stats(x) for h, x in halves(b).items()}}
    for m, b in base.items():
        adds[f"the live rule's own bets bought at the bid (upper bound), margin {m:g}"] = {
            "all": stats(at_bid(b)), **{h: stats(at_bid(x)) for h, x in halves(b).items()}}
    out["adds"] = adds

    # Wallet-level changes: the whole walk re-run with the change, then the same rule.
    wal = {}
    for label, (name, prm) in WALLET_VARIANTS.items():
        v = prep(cards_of(name, prm))
        cmp = compare(cards, cards_of(name, prm))
        row = {"all_pushed_sides": {k: cmp[w][k] for w in ("all_90",) for k in ("line_move", "win_minus_mid", "markets")},
               "line_move_by_half": {w: cmp[w]["line_move"] for w in ("days_1_60", "days_61_90")}}
        for m in (0.0, 2.0):
            b = run_rule(v, m)
            row[f"margin_{m:g}"] = {"all": stats(b), **{h: stats(x) for h, x in halves(b).items()},
                                    "d_xroi_vs_base": {k: r(v_, 2) for k, v_ in zip(
                                        ("d_pct", "se"), [None if x is None else 100 * x
                                                          for x in boot_diff(base[m], b, "xroi")])}}
        wal[label] = row
    out["wallets"] = wal

    RES.mkdir(exist_ok=True)
    (RES / "ask6.json").write_text(json.dumps(out, indent=1, default=str))
    print(json.dumps({k: out[k] for k in ("runs", "first_run", "base")}, indent=1))


if __name__ == "__main__":
    main()
