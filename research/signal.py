"""Is there a copyable signal? Every side the card scored (not only confidence 50+), one side per market at its
first appearance: does the model's push predict (a) the line moving our way after we could buy, and (b) results?

python -m research.signal  -> research/results/signal.json
"""
from __future__ import annotations

import json
import math
import time
from pathlib import Path

import numpy as np
import pandas as pd

from .card import first_bets, settle, walk
from .pricecheck import fit_beta
from .report1 import SPLIT
from .wf import DEFAULT, Prices, load, logit, prepare

RES = Path(__file__).resolve().parent / "results"


def one_side(cards: pd.DataFrame) -> pd.DataFrame:
    """First appearance of each market on the card, oriented to the side the model pushes toward (s > 0)."""
    c = cards[cards["payout"].notna() & cards["close"].notna() & (cards["s_raw"] > 0)]
    c = c.sort_values("T").drop_duplicates("condition_id", keep="first")
    return c


def clustered_slope(x, y, g):
    """OLS slope through the origin of y on x, with SE clustered by g (one game = one cluster)."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    b = float(np.sum(x * y) / np.sum(x * x))
    e = y - b * x
    df = pd.DataFrame({"g": g, "xe": x * e})
    s = df.groupby("g")["xe"].sum()
    se = float(math.sqrt((s ** 2).sum()) / np.sum(x * x))
    return b, se


def logit_beta_se(S, mid, y, g):
    """Logistic slope with offset logit(mid) and its game-clustered SE (sandwich)."""
    b = fit_beta(S, logit(mid), y, l2=0.0)
    p = 1 / (1 + np.exp(-(logit(mid) + b * S)))
    h = np.sum(p * (1 - p) * S * S)
    sc = pd.DataFrame({"g": g, "u": (y - p) * S}).groupby("g")["u"].sum()
    return b, float(math.sqrt((sc ** 2).sum()) / h)


def analyse(c: pd.DataFrame) -> dict:
    """c: one side per market, oriented to s > 0."""
    if len(c) < 30:
        return {"markets": int(len(c))}
    game = c["condition_id"].str[:0] + c["gs"].astype(str) + c["sport"].astype(str)
    pred_move = 100 * (c["p_model"] - c["mid"])      # the model's predicted edge over the mid, in points
    move = c["clv_mid"]                               # close - mid at our run, in points
    slope_move, se_move = clustered_slope(pred_move, move, game)
    y = c["payout"].where(c["payout"].isin([0, 1]))
    ok = y.notna()
    b, b_se = logit_beta_se(c.loc[ok, "s"].values, c.loc[ok, "mid"].values, y[ok].values, game[ok].values)
    q = pd.qcut(c["s"].rank(method="first"), 4, labels=["weakest", "q2", "q3", "strongest"])
    by_q = {}
    for k, g in c.groupby(q, observed=True):
        r = g[g["payout"].notna()]
        by_q[str(k)] = {"markets": int(len(g)), "avg_push_pts": round(float(100 * (g["p_model"] - g["mid"]).mean()), 2),
                        "line_move_pts": round(float(g["clv_mid"].mean()), 2),
                        "line_move_se": round(float(g["clv_mid"].std() / math.sqrt(len(g))), 2),
                        "win_minus_mid_pts": round(float(100 * (r["payout"] - r["mid"]).mean()), 2),
                        "roi_at_ask_plus_fee": round(float(r["profit"].mean()), 4),
                        "roi_se": round(float(r["profit"].std() / math.sqrt(len(r))), 4)}
    return {"markets": int(len(c)), "avg_push_pts": round(float(pred_move.mean()), 3),
            "avg_line_move_pts": round(float(move.mean()), 3),
            "avg_line_move_se": round(float(move.std() / math.sqrt(len(move))), 3),
            "move_per_point_of_push": round(slope_move, 3), "move_per_point_se": round(se_move, 3),
            "win_minus_mid_pts": round(float(100 * (y[ok] - c.loc[ok, "mid"]).mean()), 3),
            "win_minus_mid_se": round(float(100 * (y[ok] - c.loc[ok, "mid"]).std() / math.sqrt(ok.sum())), 3),
            "outcome_beta": round(b, 3), "outcome_beta_se": round(b_se, 3),
            "avg_cost_over_mid_pts": round(float(100 * (c["cost"] - c["mid"]).mean()), 3),
            "roi_all_at_ask_plus_fee": round(float(c["profit"].mean()), 4),
            "roi_se": round(float(c["profit"].std() / math.sqrt(len(c))), 4),
            "by_push_quartile": by_q}


def run(P, src, prices, markets, prm, tag, log):
    cards, _ = walk(P, src, prices, prm, log=None)
    cards = settle(cards, markets, prices)
    c = one_side(cards)
    out = {"all": analyse(c), "days_1_60": analyse(c[c["T"] < SPLIT]), "days_61_90": analyse(c[c["T"] >= SPLIT]),
           "tails_for_1plus": analyse(c[c["tails_for"] >= 1])}
    sp = {}
    for s, g in c.groupby("sport"):
        if len(g) >= 150:
            a = analyse(g)
            sp[s] = {k: a.get(k) for k in ("markets", "avg_push_pts", "avg_line_move_pts", "avg_line_move_se",
                                           "win_minus_mid_pts", "win_minus_mid_se", "roi_all_at_ask_plus_fee",
                                           "roi_se")}
    out["by_sport"] = sp
    log(tag, json.dumps(out["all"], default=str)[:900])
    return out, cards


def main():
    t0 = time.time()
    log = lambda *a: print(f"[{time.time() - t0:6.0f}s]", *a, flush=True)  # noqa: E731
    d = load()
    P = prepare(d)
    src = d["sources"]
    prices = Prices(d["mkt_prices"], d["markets"])
    dv = src["discovered_via"].fillna("{}").str.strip("{}").str.split(",")
    perf_only = src.loc[dv.map(lambda l: all(x in ("lb:all:pnl", "lb:month:pnl", "lb:week:pnl")
                                               or x.startswith("list:") for x in l if x)), "id"]
    variants = {
        "main": dict(DEFAULT),
        "strict_positions": {**DEFAULT, "strict_positions": True},
        "no_profit_board_wallets": {**DEFAULT, "exclude_wallets": set(perf_only)},
        "buy_2h_later": {**DEFAULT, "entry_offset_h": 2},
        "tails_only": {**DEFAULT, "fade_weight": 0.0},
        "fades_only": {**DEFAULT, "tail_weight": 0.0, "light_weight": 0.0},
        "no_lifetime": {**DEFAULT, "life": "none"},
    }
    out = {}
    for name, prm in variants.items():
        out[name], cards = run(P, src, prices, d["markets"], prm, name, log)
        if name == "main":
            cards.to_csv(RES / "signal_cards_main.csv.gz", index=False)
    RES.mkdir(exist_ok=True)
    (RES / "signal.json").write_text(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
