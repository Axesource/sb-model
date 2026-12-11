"""Ask 3: replace "bet at confidence 50+" with a price check, fit walk-forward.

  fair      the Polymarket mid at the run (there is no sportsbook feed in this project, so no no-vig line).
  shift     logit(p) = logit(fair) + beta x S, where S is the summed per-wallet push in log-odds (each wallet within
            +-0.15, as the card has it). beta is fit at each run on the earlier runs' card sides whose games had
            settled (logistic likelihood of the results, with logit(mid) as the offset), so no future result is used.
  bet       when p - fill >= margin, fill = the price we pay for the whole stake plus the taker fee. With no order book
            history, the fill is mid + the assumed half spread; a side is skipped if that is more than 2 cents
            from the mid (the "can't fill within 1-2c of mid" rule).
  calibration  for each band of p (50-55%, 55-60%, ...), how often those bets won.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd

from .wf import HOUR, logit

SETTLE_H = 6


def fit_beta(x: np.ndarray, off: np.ndarray, y: np.ndarray, l2: float = 1.0, iters: int = 30) -> float:
    """1-parameter logistic regression with offset (Newton), with a light ridge toward 0."""
    b = 0.0
    for _ in range(iters):
        p = 1 / (1 + np.exp(-(off + b * x)))
        g = np.sum((y - p) * x) - l2 * b
        h = -np.sum(p * (1 - p) * x * x) - l2
        step = g / h
        b -= step
        if abs(step) < 1e-7:
            break
    return float(b)


def walk_beta(cards: pd.DataFrame, target: str = "outcome") -> pd.DataFrame:
    """beta for each run, fit on the earlier runs' sides (first appearance of each side) that had settled."""
    c = cards.copy()
    c["S"] = c["s_raw"]
    first = c.sort_values("T").drop_duplicates(["condition_id", "outcome_index"], keep="first")
    first = first[first["payout"].isin([0.0, 1.0]) & first["mid"].between(0.02, 0.98)]
    betas = {}
    for T in sorted(c["T"].unique()):
        hist = first[first["gs"] + SETTLE_H * HOUR <= T]
        hist = hist[hist["S"].abs() > 0]
        if len(hist) < 200:
            betas[T] = np.nan
            continue
        if target == "outcome":
            betas[T] = fit_beta(hist["S"].values, logit(hist["mid"].values), hist["payout"].values)
        else:  # least squares of the close's log-odds move on S
            ok = hist["close"].between(0.01, 0.99)
            h = hist[ok]
            dy = logit(h["close"].values) - logit(h["mid"].values)
            betas[T] = float(np.sum(h["S"].values * dy) / (np.sum(h["S"].values ** 2) + 1.0))
    c["beta"] = c["T"].map(betas)
    c["p_fit"] = 1 / (1 + np.exp(-(logit(c["mid"]) + c["beta"] * c["S"])))
    return c


def calibration(bets: pd.DataFrame, col: str = "p_fit") -> pd.DataFrame:
    b = bets[bets["payout"].isin([0.0, 1.0])]
    edges = [0, 0.3, 0.4, 0.45, 0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 0.85, 0.9, 1.0]
    g = b.groupby(pd.cut(b[col], edges), observed=True)
    out = pd.DataFrame({"bets": g.size(), "said": g[col].mean(), "market_mid": g["mid"].mean(),
                        "won": g["payout"].mean()})
    out["won_se"] = np.sqrt(out["won"] * (1 - out["won"]) / out["bets"])
    return out.round(4)


def run_rule(cards: pd.DataFrame, margin_pts: float, max_fill_gap: float = 0.02, min_hist: int = 200) -> pd.DataFrame:
    """Bets under the price check: p_fit - (fill + fee) >= margin, fill within max_fill_gap of the mid."""
    c = cards[cards["beta"].notna()].copy()
    fill_gap = c["ask"] - c["mid"]
    ok = (fill_gap <= max_fill_gap + 1e-9) & (c["p_fit"] - c["cost"] >= margin_pts / 100)
    return c[ok].sort_values("T").drop_duplicates(["condition_id", "outcome_index"], keep="first")


def main():
    """The price check on the final model's walk-forward card (60/40, ratings per sport, fades weighted 0): the push
    size fitted at each run on the results so far, the rule at several margins (all 90 days and each half), and
    calibration. research/results/ask3_with_fades.json is the same card with fades at half weight, and
    ask3_split60_one_rating.json the 60/40 card with one rating per wallet."""
    import json

    from .card import first_bets
    from .paired import Walks
    from .report1 import SPLIT, by, sport_group, summary
    from .signal import logit_beta_se
    from .wf import FINAL

    res = Path(__file__).resolve().parent / "results"
    cards = Walks().get("no_fades_w06_sport", FINAL)
    out = {}
    for target in ("outcome", "close"):
        c = walk_beta(cards, target)
        betas = c.drop_duplicates("T").set_index("T")["beta"].dropna()
        out[f"beta_{target}"] = {"final": round(float(betas.iloc[-1]), 3), "median": round(float(betas.median()), 3),
                                 "at_split": round(float(betas[betas.index <= SPLIT].iloc[-1]), 3)}
        if target == "outcome":
            # The push size on every settled side, with its game-clustered standard error.
            f = c.sort_values("T").drop_duplicates(["condition_id", "outcome_index"], keep="first")
            f = f[f["payout"].isin([0.0, 1.0]) & f["mid"].between(0.02, 0.98) & (f["S"].abs() > 0)]
            b, se = logit_beta_se(f["S"].values, f["mid"].values, f["payout"].values,
                                  (f["gs"].astype(str) + f["sport"].astype(str)).values)
            out["beta_outcome"].update(all_data=round(b, 3), all_data_se=round(se, 3))
        rules = {"confidence_50 (current)": summary(first_bets(c, lambda x: x["confidence"] >= 50))}
        for m in (0.0, 0.5, 1.0, 1.5, 2.0, 3.0):
            b = run_rule(c, m)
            rules[f"edge_{m}pt"] = summary(b)
            rules[f"edge_{m}pt_days_1_60"] = summary(b[b["T"] < SPLIT])
            rules[f"edge_{m}pt_days_61_90"] = summary(b[b["T"] >= SPLIT])
        out[f"rules_{target}"] = rules
        allc = c[c["beta"].notna()].sort_values("T").drop_duplicates(["condition_id", "outcome_index"], keep="first")
        out[f"{target}_calibration_all_sides"] = calibration(allc[allc["p_fit"] >= 0.5]).reset_index().astype(
            str).to_dict("records")
        if target == "outcome":
            for m in (0.0, 2.0):
                b = run_rule(c, m)
                out[f"outcome_edge{int(m)}_calibration"] = calibration(b).reset_index().astype(str).to_dict("records")
            b0 = run_rule(c, 0.0)
            out["outcome_edge0_by_sport"] = by(b0.assign(sport_g=b0["sport"].map(sport_group)), "sport_g")
    # The rule as it runs live: the push size fixed at push_scale = 1 (the fits above are consistent with 1), on the
    # same runs as the fitted rule (those with 200+ settled sides before them).
    c = walk_beta(cards, "outcome")
    c["p_fit"] = 1 / (1 + np.exp(-(logit(c["mid"]) + c["S"])))
    rules = {}
    for m in (0.0, 0.5, 1.0, 1.5, 2.0, 3.0):
        b = run_rule(c, m)
        rules[f"edge_{m}pt"] = summary(b)
        rules[f"edge_{m}pt_days_1_60"] = summary(b[b["T"] < SPLIT])
        rules[f"edge_{m}pt_days_61_90"] = summary(b[b["T"] >= SPLIT])
    out["rules_live_scale_1"] = rules
    allc = c[c["beta"].notna()].sort_values("T").drop_duplicates(["condition_id", "outcome_index"], keep="first")
    out["live_scale_1_calibration_all_sides"] = calibration(allc[allc["p_fit"] >= 0.5]).reset_index().astype(
        str).to_dict("records")
    for m in (0.0, 2.0):
        out[f"live_scale_1_edge{int(m)}_calibration"] = calibration(run_rule(c, m)).reset_index().astype(
            str).to_dict("records")
    b2 = run_rule(c, 2.0)
    out["live_scale_1_edge2_by_sport"] = by(b2.assign(sport_g=b2["sport"].map(sport_group)), "sport_g")
    (res / "ask3.json").write_text(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
