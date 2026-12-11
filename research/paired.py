"""Paired checks on the same games: does a change to the model make the card better than the one before it?

Every variant is walked forward over all 90 days (ratings re-made at each nightly run from what was known then).
For each, every market the card scored, once (its first run), on the side the model pushes toward:
  line_move      the push-weighted move of the price from our run to the close, in points (the CLV we could copy)
  win_minus_mid  the push-weighted (result - price at our run), in points
Two variants are compared on the same games with a game-clustered bootstrap (Poisson weights, 4,000 draws):
diff = B - A, its standard error, and the share of draws in which B is better.

python -m research.paired   -> research/results/paired_checks.json (walks are cached in research/cache/)
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

from .card import runs, settle, walk
from .report1 import SPLIT
from .signal import one_side
from .wf import DEFAULT, Prices, load, prepare

RES = Path(__file__).resolve().parent / "results"
CACHE = Path(__file__).resolve().parent / "cache"

VARIANTS = {
    "live_w06": dict(DEFAULT),                                                # the live model: 60/40, lifetime start
    "w09": {**DEFAULT, "clv_weight": 0.9},                                     # ask 1's first answer: 90/10
    "w09_perbet": {**DEFAULT, "clv_weight": 0.9, "life": "perbet"},            # 90/10 + ask 4.1
    "w06_none": {**DEFAULT, "life": "none"},                                   # no lifetime start (no look-ahead)
    "w09_none": {**DEFAULT, "clv_weight": 0.9, "life": "none"},
    "w06_perbet": {**DEFAULT, "life": "perbet"},
    "w075_perbet": {**DEFAULT, "clv_weight": 0.75, "life": "perbet"},
}
PAIRS = [("live_w06", "w09"), ("w09", "w09_perbet"), ("live_w06", "w09_perbet"), ("w06_none", "w09_none"),
         ("w06_perbet", "w09_perbet"), ("w06_perbet", "w075_perbet"), ("w06_none", "w06_perbet"),
         ("w09_none", "w09_perbet"), ("live_w06", "w06_none"), ("live_w06", "w06_perbet")]
WINDOWS = {"all_90": lambda c: c, "days_1_60": lambda c: c[c["T"] < SPLIT],
           "days_61_90": lambda c: c[c["T"] >= SPLIT]}


def per_game(c: pd.DataFrame, ycol: str) -> pd.DataFrame:
    push = 100 * (c["p_model"] - c["mid"])
    g = c["gs"].astype(str) + c["sport"].astype(str)
    return pd.DataFrame({"g": g, "num": push * c[ycol], "den": push}).groupby("g")[["num", "den"]].sum()


def paired(cA: pd.DataFrame, cB: pd.DataFrame, ycol: str, B: int = 4000, seed: int = 7) -> dict:
    a, b = per_game(cA, ycol), per_game(cB, ycol)
    G = a.index.union(b.index)
    a, b = a.reindex(G, fill_value=0.0), b.reindex(G, fill_value=0.0)
    W = np.random.default_rng(seed).poisson(1.0, size=(B, len(G))).astype(float)
    diff = (W @ b["num"].values) / (W @ b["den"].values) - (W @ a["num"].values) / (W @ a["den"].values)
    pa, pb = a["num"].sum() / a["den"].sum(), b["num"].sum() / b["den"].sum()
    return {"A": round(float(pa), 3), "B": round(float(pb), 3), "diff": round(float(pb - pa), 3),
            "diff_se": round(float(diff.std()), 3), "share_B_better": round(float((diff > 0).mean()), 3),
            "games": int(len(G))}


def sides(cards: pd.DataFrame) -> pd.DataFrame:
    s = one_side(cards)
    return s.assign(win_minus_mid=100 * (s["payout"] - s["mid"]))


def compare(cA: pd.DataFrame, cB: pd.DataFrame) -> dict:
    out = {}
    for wn, f in WINDOWS.items():
        a, b = sides(f(cA)), sides(f(cB))
        out[wn] = {"line_move": paired(a, b, "clv_mid"), "win_minus_mid": paired(a, b, "win_minus_mid"),
                   "markets": [int(len(a)), int(len(b))]}
    return out


class Walks:
    """Settled walk-forward cards for a set of parameters, cached on disk by name."""

    def __init__(self, log=print):
        self.d = load()
        self.P = prepare(self.d)
        self.prices = Prices(self.d["mkt_prices"], self.d["markets"])
        self.log = log
        CACHE.mkdir(exist_ok=True)

    def get(self, name: str, prm: dict) -> pd.DataFrame:
        f = CACHE / f"cards_{name}.pkl"
        if f.exists():
            return pd.read_pickle(f)
        c, _ = walk(self.P, self.d["sources"], self.prices, prm, run_times=runs(self.P), log=None)
        c = settle(c, self.d["markets"], self.prices)
        c.to_pickle(f)
        self.log("walked", name, len(c))
        return c


def main():
    t0 = time.time()
    log = lambda *a: print(f"[{time.time() - t0:6.0f}s]", *a, flush=True)  # noqa: E731
    w = Walks(log)
    cards = {k: w.get(k, prm) for k, prm in VARIANTS.items()}
    out = {}
    for A, B in PAIRS:
        out[f"{A} -> {B}"] = compare(cards[A], cards[B])
        log(A, "->", B, json.dumps(out[f"{A} -> {B}"]["all_90"]))
    RES.mkdir(exist_ok=True)
    (RES / "paired_checks.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
