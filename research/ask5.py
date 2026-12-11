"""Ask 5 (11 Dec): are the card's edges too big? The push size fitted to the close, walk-forward, beside the live
push size of 1: the bet rule at each margin under each, and which push size out-of-sample CLV supports for sizing.

  versions  live      logit(p) = logit(mid) + clamp(1 x S, +-0.35), as the card has it (push_scale = 1)
            close     the same with beta fitted at each run on the earlier runs' sides: least squares of the close's
                      log-odds move on S (research.pricecheck.walk_beta, target "close")
            clv_bets  beta fitted at each run the same way, but only on the earlier runs' bets: the sides the live rule
                      took at margin 0, the first time each, whose games had started
            clv_mean  beta fitted at each run on the same earlier bets so that the moves it predicts add up to the
                      moves the closes made (in price, not log-odds): the push size that makes the predicted edge
                      match the CLV on average, which is what Kelly needs
  edge check  on the live rule's bets, the mean edge each version predicted (its chance less the ask and the fee)
              against the CLV the bets got after the fee (close - cost), out of sample: each run's beta uses only
              earlier games. (The replay's other tables report clv_ask, the close less the ask, before the fee.)
  sizing    quarter Kelly, at most 1% of the bankroll a bet, from each version's chance, judged by the expected log
            growth of the bankroll if the close is the true chance (the CLV view), and by the realized growth.

python -m research.ask5  ->  research/results/ask5.json (reads the walk-forward cards cached by research.paired).
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from .pricecheck import SETTLE_H, run_rule, walk_beta
from .wf import HOUR, logit

MARGINS = (0.0, 0.5, 1.0, 1.5, 2.0, 3.0)
KF, CAP = 0.25, 0.01
GRID = (0.15, 0.27, 0.4, 0.5, 0.6, 0.75, 1.0, 1.25)


def p_of(mid, S, k):
    return 1 / (1 + np.exp(-(logit(np.asarray(mid, float)) + np.clip(np.asarray(k, float) * S, -0.35, 0.35))))


def mean_se(x) -> tuple[float | None, float | None]:
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    if len(x) == 0:
        return None, None
    if len(x) == 1:
        return float(x.mean()), None
    return float(x.mean()), float(x.std(ddof=1) / np.sqrt(len(x)))


def r(v, d=3):
    return None if v is None else round(float(v), d)


def close_fit(h: pd.DataFrame) -> float:
    dy = logit(h["close"].values) - logit(h["mid"].values)
    return float(np.sum(h["S"].values * dy) / (np.sum(h["S"].values ** 2) + 1.0))


def walk_k_on_bets(c: pd.DataFrame, min_bets: int = 50) -> pd.Series:
    """beta per run, fitted on the earlier runs' live-rule bets (margin 0, first time each side) whose games had
    started at least SETTLE_H hours before the run, on the close."""
    live = c.assign(p_fit=p_of(c["mid"], c["S"], 1.0))
    bets = run_rule(live, 0.0)
    bets = bets[bets["close"].between(0.01, 0.99) & (bets["S"].abs() > 0)]
    ks = {}
    for T in sorted(c["T"].unique()):
        h = bets[bets["gs"] + SETTLE_H * HOUR <= T]
        ks[T] = close_fit(h) if len(h) >= min_bets else np.nan
    return pd.Series(ks)


def mean_match(h: pd.DataFrame) -> float:
    """The push size k at which the predicted moves (p_k - mid) sum to the closes' moves (close - mid)."""
    want = float((h["close"] - h["mid"]).sum())
    lo, hi = 0.0, 3.0
    if float((p_of(h["mid"], h["S"], hi) - h["mid"]).sum()) < want:
        return hi
    if want <= 0:
        return 0.0
    for _ in range(50):
        k = (lo + hi) / 2
        if float((p_of(h["mid"], h["S"], k) - h["mid"]).sum()) < want:
            lo = k
        else:
            hi = k
    return (lo + hi) / 2


def walk_k_mean(c: pd.DataFrame, min_bets: int = 50) -> pd.Series:
    """The mean-matching push size per run, from the earlier runs' live-rule bets (as walk_k_on_bets)."""
    live = c.assign(p_fit=p_of(c["mid"], c["S"], 1.0))
    bets = run_rule(live, 0.0)
    bets = bets[bets["close"].notna() & (bets["S"].abs() > 0)]
    ks = {}
    for T in sorted(c["T"].unique()):
        h = bets[bets["gs"] + SETTLE_H * HOUR <= T]
        ks[T] = mean_match(h) if len(h) >= min_bets else np.nan
    return pd.Series(ks)


def summary(b: pd.DataFrame, pred_col: str = "pred") -> dict:
    res = b[b["payout"].notna()]
    roi, roi_se = mean_se(res["profit"])
    clv, clv_se = mean_se(b["clv_ask"])
    net, net_se = mean_se(b["clv_cost"])
    pred, _ = mean_se(b[pred_col]) if pred_col in b else (None, None)
    return {"bets": int(len(b)), "roi": r(roi, 4), "roi_se": r(roi_se, 4), "clv_vs_ask_pts": r(clv),
            "clv_vs_ask_se": r(clv_se), "clv_after_fee_pts": r(net), "clv_after_fee_se": r(net_se),
            "predicted_edge_pts": r(pred)}


def kelly_f(p, cost):
    return np.minimum(CAP, KF * np.maximum(0.0, p - cost) / (1 - cost))


def growth(b: pd.DataFrame, f: np.ndarray) -> dict:
    """Bankroll growth from staking f of the bankroll on each bet (bets placed one at a time, sizes as fractions of
    the bankroll at the time): expected if the close is the true chance, and realized from the results."""
    cost = b["cost"].values
    q = np.clip(b["close"].values, 0.005, 0.995)
    win = np.log1p(f * (1 - cost) / cost)
    lose = np.log1p(-f)
    eg = q * win + (1 - q) * lose
    pay = b["payout"].values
    rg = np.where(pay == 1, win, np.where(pay == 0, lose, np.log1p(f * (0.5 / cost - 1))))
    rg = np.where(np.isnan(pay), 0.0, rg)
    staked = f.sum()
    return {"bets_staked": int((f > 0).sum()), "avg_stake_pct": r(100 * f[f > 0].mean() if (f > 0).any() else 0, 3),
            "expected_growth_pct": r(100 * eg.sum(), 3), "realized_growth_pct": r(100 * rg.sum(), 3),
            "stake_weighted_clv_per_dollar_pct": r(100 * np.sum(f * (q - cost) / cost) / staked if staked else None, 3)}


def main():
    from .paired import Walks
    from .report1 import SPLIT
    from .wf import FINAL

    cards = Walks().get("no_fades_w06_sport", FINAL)
    base = walk_beta(cards, "outcome")  # S, and the runs with 200+ settled sides before them (the beta mask)
    close = walk_beta(cards, "close")
    base["beta_close"] = close["beta"].values
    base["beta_clv_bets"] = base["T"].map(walk_k_on_bets(base))
    base["beta_clv_mean"] = base["T"].map(walk_k_mean(base))
    # The same runs for every version: those where every fitted beta exists.
    base = base[base["beta"].notna() & base["beta_close"].notna() & base["beta_clv_bets"].notna()
                & base["beta_clv_mean"].notna()].copy()
    # The replay's clv_ask is the close less the ask, before the fee (research/card.py); after the fee:
    base["clv_cost"] = 100 * (base["close"] - base["cost"])
    base["p_live"] = p_of(base["mid"], base["S"], 1.0)
    base["p_close"] = p_of(base["mid"], base["S"], base["beta_close"].values)
    base["p_clv_bets"] = p_of(base["mid"], base["S"], base["beta_clv_bets"].values)
    base["p_clv_mean"] = p_of(base["mid"], base["S"], base["beta_clv_mean"].values)

    out = {"runs": int(base["T"].nunique()),
           "first_run": pd.Timestamp(base["T"].min(), unit="s", tz="UTC").isoformat(),
           "beta_close": {"final": r(base.sort_values("T")["beta_close"].iloc[-1]),
                          "median": r(base.drop_duplicates("T")["beta_close"].median())},
           "beta_clv_bets": {"final": r(base.sort_values("T")["beta_clv_bets"].iloc[-1]),
                             "median": r(base.drop_duplicates("T")["beta_clv_bets"].median())},
           "beta_clv_mean": {"final": r(base.sort_values("T")["beta_clv_mean"].iloc[-1]),
                             "median": r(base.drop_duplicates("T")["beta_clv_mean"].median()),
                             "at_split": r(base[base["T"] < SPLIT].sort_values("T")["beta_clv_mean"].iloc[-1]),
                             "by_week": {pd.Timestamp(t, unit="s", tz="UTC").strftime("%Y-%m-%d"): r(v)
                                         for t, v in base.drop_duplicates("T").set_index("T")["beta_clv_mean"]
                                         .iloc[::7].items()}}}
    allb = base.copy()
    allb["S"] = allb["S"].astype(float)

    # 1. The bet rule at each margin under each version.
    tables = {}
    for v in ("live", "close", "clv_bets", "clv_mean"):
        c = base.assign(p_fit=base[f"p_{v}"])
        rows = {}
        for m in MARGINS:
            b = run_rule(c, m)
            b = b.assign(pred=100 * (b["p_fit"] - b["cost"]))
            rows[f"edge_{m}pt"] = summary(b)
            rows[f"edge_{m}pt_days_1_60"] = summary(b[b["T"] < SPLIT])
            rows[f"edge_{m}pt_days_61_90"] = summary(b[b["T"] >= SPLIT])
        tables[v] = rows
    out["rules"] = tables

    # 2. The edge check: on the live rule's bets, what each version predicted against the entry CLV they got.
    live = base.assign(p_fit=base["p_live"])
    checks = {}
    for m in (0.0, 1.0, 2.0):
        b = run_rule(live, m)
        row = {"bets": int(len(b))}
        cl, cl_se = mean_se(b["clv_cost"])
        row["clv_after_fee_pts"], row["clv_after_fee_se"] = r(cl), r(cl_se)
        row["clv_vs_ask_pts"] = r(b["clv_ask"].mean())
        for v in ("live", "close", "clv_bets", "clv_mean"):
            row[f"predicted_{v}_pts"] = r(100 * (b[f"p_{v}"] - b["cost"]).mean())
            for half, sel in (("days_1_60", b["T"] < SPLIT), ("days_61_90", b["T"] >= SPLIT)):
                row[f"predicted_{v}_pts_{half}"] = r(100 * (b.loc[sel, f"p_{v}"] - b.loc[sel, "cost"]).mean())
        for half, sel in (("days_1_60", b["T"] < SPLIT), ("days_61_90", b["T"] >= SPLIT)):
            m_, se_ = mean_se(b.loc[sel, "clv_cost"])
            row[f"clv_after_fee_pts_{half}"], row[f"clv_after_fee_se_{half}"] = r(m_), r(se_)
            row[f"bets_{half}"] = int(sel.sum())
        # The push size the bets' closes imply (least squares of the close's log-odds move on S, these bets only).
        ok = b[b["close"].between(0.01, 0.99)]
        row["implied_beta_all"] = r(close_fit(ok))
        row["implied_beta_days_1_60"] = r(close_fit(ok[ok["T"] < SPLIT]))
        row["implied_beta_days_61_90"] = r(close_fit(ok[ok["T"] >= SPLIT]))
        checks[f"live_rule_edge_{m}pt"] = row
    out["edge_check"] = checks

    # 3. Sizing: quarter Kelly from each version's chance on the live rule's bets (margin 2, the live one, and 0).
    sizing = {}
    for m in (2.0, 0.0):
        b = run_rule(live, m)
        b = b[b["close"].notna()]
        rows = {}
        for v in ("live", "close", "clv_bets", "clv_mean"):
            f = kelly_f(b[f"p_{v}"].values, b["cost"].values)
            rows[v] = {"all": growth(b, f),
                       "days_1_60": growth(b[b["T"] < SPLIT], f[(b["T"] < SPLIT).values]),
                       "days_61_90": growth(b[b["T"] >= SPLIT], f[(b["T"] >= SPLIT).values])}
        grid = {}
        for k in GRID:
            f = kelly_f(p_of(b["mid"], b["S"], k), b["cost"].values)
            early = (b["T"] < SPLIT).values
            grid[str(k)] = {"days_1_60": growth(b[early], f[early]), "days_61_90": growth(b[~early], f[~early])}
        best = max(GRID, key=lambda k: grid[str(k)]["days_1_60"]["expected_growth_pct"])
        rows["fixed_scale_grid"] = grid
        rows["best_scale_on_days_1_60"] = best
        rows["best_scale_days_61_90"] = grid[str(best)]["days_61_90"]
        sizing[f"live_rule_edge_{m}pt"] = rows
    out["sizing"] = sizing

    res = Path(__file__).resolve().parent / "results"
    (res / "ask5.json").write_text(json.dumps(out, indent=1, default=str))
    print(json.dumps(out, indent=1, default=str)[:20000])


if __name__ == "__main__":
    main()
