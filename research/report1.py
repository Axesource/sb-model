"""Ask 1: walk-forward backtest of the live model, and the days 1-60 / 61-90 persistence test.

python -m research.report1            (reads research/data/, writes research/results/ask1_*.json and .csv)
"""
from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from .card import first_bets, runs, settle, walk
from .wf import DAY, DEFAULT, HOUR, Prices, load, prepare, role_ranks, score_asof

RES = Path(__file__).resolve().parent / "results"
SPLIT = int(pd.Timestamp("2026-11-10", tz="UTC").timestamp())   # day 61 (day 1 = 11 Sep)
START = int(pd.Timestamp("2026-09-11", tz="UTC").timestamp())
END = int(pd.Timestamp("2026-12-11", tz="UTC").timestamp())
BANDS = [(50, 59), (60, 69), (70, 79), (80, 89), (90, 100)]


def mean_se(x):
    x = pd.Series(x).dropna()
    if len(x) == 0:
        return None, None
    return float(x.mean()), float(x.std(ddof=1) / math.sqrt(len(x))) if len(x) > 1 else None


def summary(b: pd.DataFrame) -> dict:
    res = b[b["payout"].notna()]
    wins = int((res["payout"] == 1).sum())
    losses = int((res["payout"] == 0).sum())
    pushes = int((res["payout"] == 0.5).sum())
    roi, roi_se = mean_se(res["profit"])
    ca, ca_se = mean_se(b["clv_ask"])
    cm, cm_se = mean_se(b["clv_mid"])
    return {"picks": int(len(b)), "settled": int(len(res)), "wins": wins, "losses": losses, "pushes": pushes,
            "hit_rate": round(wins / (wins + losses), 4) if wins + losses else None,
            "avg_price": round(float(b["ask"].mean()), 4) if len(b) else None,
            "breakeven_hit": round(float(res["cost"].mean()), 4) if len(res) else None,
            "roi": None if roi is None else round(roi, 4), "roi_se": None if roi_se is None else round(roi_se, 4),
            "clv_entry_vs_close_pts": None if ca is None else round(ca, 3),
            "clv_entry_se": None if ca_se is None else round(ca_se, 3),
            "line_move_after_run_pts": None if cm is None else round(cm, 3),
            "line_move_se": None if cm_se is None else round(cm_se, 3)}


def by(b: pd.DataFrame, key) -> dict:
    return {str(k): summary(g) for k, g in b.groupby(key)}


def band(c):
    for lo, hi in BANDS:
        if lo <= c <= hi:
            return f"{lo}-{hi}"
    return "<50"


def sport_group(s: str) -> str:
    major = {"nfl", "nba", "nhl", "mlb", "cfb", "cbb", "epl", "ucl", "lal", "sea", "bun", "fl1", "ufc", "atp", "wta",
             "cs2", "lol", "dota2", "val", "mls"}
    return s if s in major else "other"


def persistence(P: pd.DataFrame, src: pd.DataFrame, prm: dict) -> dict:
    """Rate on days 1-60, test on days 61-90."""
    train = P[P["gs"] < SPLIT]
    test = P[(P["gs"] >= SPLIT) & (P["gs"] < END)]
    sc = score_asof(train, src, SPLIT, prm, future=P)
    kcol = "kind_bf"
    t = test[(test[kcol] == "ok") & test["lag_clv_bf"].notna()]
    g = t.groupby("wallet_id")["lag_clv_bf"]
    fut = pd.DataFrame({"n_test": g.size(), "clv_test": g.mean(), "sd_test": g.std(ddof=1)})
    ts = test[(test[kcol] == "ok") & test["settled"]].groupby("wallet_id")
    fut["pnl_test"] = ts["pnl"].sum()
    fut["staked_test"] = ts["buy_usdc"].sum()
    fut["roi_test"] = fut["pnl_test"] / fut["staked_test"].where(fut["staked_test"] > 0)
    fut["se_test"] = fut["sd_test"] / np.sqrt(fut["n_test"].where(fut["n_test"] > 1))
    j = sc.join(fut, how="left")
    out = {"train_roles": j["role"].value_counts().to_dict()}
    for role in ("tail", "light_tail", "fade"):
        r = j[j["role"] == role]
        active = r[r["n_test"].fillna(0) >= 10]
        bets = t[t["wallet_id"].isin(r.index)]
        m, se = mean_se(bets["lag_clv_bf"])
        # Cluster-robust SE across wallets for the pooled mean.
        wm = bets.groupby("wallet_id")["lag_clv_bf"].agg(["sum", "size"])
        cl_se = None
        if len(wm) > 1 and m is not None:
            resid = wm["sum"] - m * wm["size"]
            cl_se = float(math.sqrt((resid ** 2).sum()) / wm["size"].sum())
        out[role] = {
            "wallets": int(len(r)), "bet_in_test": int((r["n_test"].fillna(0) > 0).sum()),
            "with_10plus_test_bets": int(len(active)),
            "still_beat_close": int((active["clv_test"] > 0).sum()),
            "still_beat_close_beyond_luck": int((active["clv_test"] > 1.96 * active["se_test"]).sum()),
            "now_below_close_beyond_luck": int((active["clv_test"] < -1.96 * active["se_test"]).sum()),
            "test_bets": int(len(bets)), "test_clv_pooled": None if m is None else round(m, 3),
            "test_clv_pooled_se_clustered": None if cl_se is None else round(cl_se, 3),
            "test_clv_median_wallet": None if active.empty else round(float(active["clv_test"].median()), 3),
            "test_roi_pooled": round(float(fut.loc[fut.index.isin(r.index), "pnl_test"].sum()
                                           / max(fut.loc[fut.index.isin(r.index), "staked_test"].sum(), 1)), 4),
        }
    # Which past stat predicts next-30-day CLV? Wallets with 20+ CLV bets in both periods.
    lb = src.set_index("id")["lb_pnl"]
    j["life_pnl"] = lb.reindex(j.index)
    j["roi_train"] = j["roi"]
    j["per_share_train"] = 100 * j["pnl"] / j["shares"].where(j["shares"] > 0)
    j["clv_train"] = j["lag_clv"]
    both = j[(j["n"] >= 20) & (j["n_test"] >= 20) & ~j["role"].isin(["excluded"])].copy()
    stats = {}
    for col in ("clv_train", "shrunk_edge", "roi_train", "per_share_train", "results_edge", "rating", "life_pnl",
                "life_edge", "pnl", "raw_clv"):
        x = both[[col, "clv_test", "n_test"]].dropna()
        if len(x) < 20:
            continue
        rho = x[col].rank().corr(x["clv_test"].rank())
        r = x[col].corr(x["clv_test"])
        q = pd.qcut(x[col].rank(method="first"), 5, labels=False)
        top, bottom = x.loc[q == 4], x.loc[q == 0]
        stats[col] = {"wallets": int(len(x)), "spearman": round(float(rho), 3), "pearson": round(float(r), 3),
                      "top_fifth_test_clv": round(float(np.average(top["clv_test"], weights=top["n_test"])), 3),
                      "bottom_fifth_test_clv": round(float(np.average(bottom["clv_test"], weights=bottom["n_test"])), 3)}
    out["predictors"] = stats
    out["predictor_wallets"] = int(len(both))
    # The blend: rating = w x CLV part + (1 - w) x results part, scored on next-30-day CLV.
    grid = {}
    k, kr = prm["shrink_k"], prm["results_k"]
    clv_part = both["shrunk_edge"] + both["life_edge"] * k / (both["n"] + k)
    res_part = both["results_edge"].fillna(0) + both["life_edge"] * kr / (both["n_eff"] + kr)
    for w in np.round(np.arange(0, 1.01, 0.1), 1):
        rt = w * clv_part + (1 - w) * res_part
        x = pd.DataFrame({"r": rt, "y": both["clv_test"], "n": both["n_test"]}).dropna()
        top = x.sort_values("r", ascending=False).head(50)
        grid[str(w)] = {"spearman": round(float(x["r"].rank().corr(x["y"].rank())), 4),
                        "top50_test_clv": round(float(np.average(top["y"], weights=top["n"])), 3)}
    out["blend_grid"] = grid
    # Same, but over every wallet with 50+ CLV bets in days 1-60 (the ranked ones), any test count >= 5.
    return out, j


def main():
    t0 = time.time()
    d = load()
    P = prepare(d)
    src = d["sources"]
    RES.mkdir(exist_ok=True)
    log = lambda *a: print(f"[{time.time() - t0:6.0f}s]", *a, flush=True)  # noqa: E731
    log("picks", len(P), "with backfilled CLV", int(P["lag_clv_bf"].notna().sum()),
        "with database CLV", int(P["lag_clv"].notna().sum()))
    prices = Prices(d["mkt_prices"], d["markets"])
    out = {}
    variants = {"main": dict(DEFAULT), "no_lifetime": {**DEFAULT, "life": "none"},
                "lifetime_as_live": {**DEFAULT, "life": "live"}}
    which = sys.argv[1:] or list(variants)
    for name in which:
        prm = variants[name]
        cards, _ = walk(P, src, prices, prm, log=log)
        cards = settle(cards, d["markets"], prices)
        cards.to_csv(RES / f"ask1_cards_{name}.csv.gz", index=False)
        bets = first_bets(cards, lambda c: c["confidence"] >= 50)
        bets = bets.assign(band=bets["confidence"].map(band), sport_g=bets["sport"].map(sport_group))
        first_seen = first_bets(cards, lambda c: c["confidence"].notna())
        o = {"all_bets": summary(bets), "by_band": by(bets, "band"), "by_sport": by(bets, "sport_g"),
             "by_half": by(bets, bets["T"] >= SPLIT),
             "all_card_sides_by_model_shift": by(first_seen, pd.cut(first_seen["s"], [-0.36, -0.1, -0.02, 0.02, 0.1,
                                                                                       0.2, 0.36]))}
        out[name] = o
        log(name, json.dumps(o["all_bets"]))
        out[name + "_persistence"], j = persistence(P, src, prm)
        j.to_csv(RES / f"ask1_persistence_{name}.csv.gz")
        log(name, "persistence", json.dumps(out[name + "_persistence"], default=str)[:2000])
    (RES / "ask1.json").write_text(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
