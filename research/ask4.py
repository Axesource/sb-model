"""Ask 4: five rating changes, one at a time, each kept only if it improves out-of-sample CLV.

main (python -m research.ask4 -> research/results/ask4_paired.json), the answer
  Each change is walked forward over all 90 days (ratings re-made at every nightly run from what was known then) on
  top of the live model (60/40 split, lifetime start: the paired checks kept both, research/paired.py) and whatever
  passed before it, and compared with it on the same games (research/paired.py).
  Rule, set before running: keep a change only if the push-weighted line move after our run (the CLV we could
  copy) goes up by at least one standard error (84%+ of game-clustered bootstrap draws better) and win-minus-mid
  does not fall by more than two standard errors. Then the fades on their own, and the card with and without them.

first_pass (-> research/results/ask4_split90_days61_90.json), superseded
  The same five changes on top of a 90/10 split, scored on days 61-90 only (ratings from days 1-60 for the
  wallet-level numbers). The paired checks then showed 90/10 doesn't beat 60/40 on the card, and that a 30-day
  window can't tell these changes apart (4.1 looked better on days 61-90 and worse on days 1-60), so main replaced
  it. Its numbers:
  followed CLV   (secondary) the CLV (close minus the price 10 minutes after their entry) of the tails' and lighter
                 tails' bets in days 61-90, each bet weighted as the model would weight it.
  rank           Spearman correlation between each wallet's day-60 rating and its CLV over days 61-90.
  card           the walk-forward card over days 61-90: the push-weighted line move after our run, and the
                 confidence-50 picks.
"""
from __future__ import annotations

import json
import math
import time
from pathlib import Path

import numpy as np
import pandas as pd

from .card import first_bets, runs, settle, walk
from .report1 import END, SPLIT, summary
from .wf import DEFAULT, HOUR, Prices, load, prepare, score_asof

RES = Path(__file__).resolve().parent / "results"


def copy_groups(P: pd.DataFrame, before: int, window: int = 600, min_co: int = 10, min_share: float = 0.3) -> dict:
    """Wallets that keep buying the same side within `window` seconds of each other, from games before `before`.
    Linked if 10+ such bets and they make 30%+ of the smaller wallet's bets; groups are the linked components."""
    X = P[(P["gs"] < before) & P["first_at"].notna()][["token", "wallet_id", "first_at"]].copy()
    X["first_at"] = X["first_at"].astype(np.int64)
    n_w = X.groupby("wallet_id").size()
    X = X.sort_values(["token", "first_at"])
    tok = X["token"].values
    wal = X["wallet_id"].values
    ts = X["first_at"].values
    pairs = {}
    start = 0
    N = len(X)
    while start < N:
        end = start
        while end < N and tok[end] == tok[start]:
            end += 1
        if end - start > 1:
            j0 = start
            for i in range(start, end):
                while ts[i] - ts[j0] > window:
                    j0 += 1
                for j in range(j0, i):
                    a, b = (wal[i], wal[j]) if wal[i] < wal[j] else (wal[j], wal[i])
                    if a != b:
                        pairs[(a, b)] = pairs.get((a, b), 0) + 1
        start = end
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    links = 0
    for (a, b), c in pairs.items():
        if c >= min_co and c / min(n_w.get(a, 1), n_w.get(b, 1)) >= min_share:
            parent[find(a)] = find(b)
            links += 1
    groups = {}
    for w in list(parent):
        groups.setdefault(find(w), []).append(w)
    out = {}
    for root, members in groups.items():
        if len(members) > 1:
            for m in members:
                out[m] = f"g{root}"
    return out


def followed_clv(P: pd.DataFrame, src: pd.DataFrame, prm: dict) -> dict:
    train = P[P["gs"] < SPLIT]
    sc = score_asof(train, src, SPLIT, prm, future=P)
    test = P[(P["gs"] >= SPLIT) & (P["gs"] < END) & (P["kind_bf"] == "ok") & P["lag_clv_bf"].notna()]
    t = test.join(sc[["role", "rating", "median_stake"]], on="wallet_id", how="inner")
    sr = sc.attrs.get("sport_rating")
    if prm.get("per_sport") and sr is not None:
        key = pd.MultiIndex.from_arrays([t["wallet_id"], t["sport"]])
        rs = sr.reindex(key).values
        t = t.assign(rating=np.where(np.isnan(rs), t["rating"].values, rs))
    conv = np.minimum(3, (t["buy_usdc"].round() / t["median_stake"].round().where(t["median_stake"] > 0)).fillna(1))
    rw = np.select([t["role"] == "tail", t["role"] == "light_tail", t["role"] == "fade"],
                   [prm.get("tail_weight", 1.0), prm.get("light_weight", 0.5), prm.get("fade_weight", 0.5)], 0.0)
    t = t.assign(wt=np.abs(t["rating"]) * conv * rw)
    groups = prm.get("groups") or {}
    if groups:
        # A group's bets on one side count once: split the weight among the members that bet it.
        t = t.assign(g=[groups.get(w, f"w{w}") for w in t["wallet_id"]])
        t["wt"] = t["wt"] / t.groupby(["token", "g"])["wt"].transform("size")
    out = {}
    for name, roles in (("followed", ("tail", "light_tail")), ("fades", ("fade",))):
        x = t[t["role"].isin(roles) & (t["wt"] > 0)]
        if x.empty:
            out[name] = {"bets": 0}
            continue
        m = float(np.average(x["lag_clv_bf"], weights=x["wt"]))
        # Wallet-clustered SE of the weighted mean.
        g = x.assign(r=x["wt"] * (x["lag_clv_bf"] - m)).groupby("wallet_id")["r"].sum()
        se = float(math.sqrt((g ** 2).sum()) / x["wt"].sum())
        out[name] = {"bets": int(len(x)), "wallets": int(x["wallet_id"].nunique()), "clv": round(m, 3),
                     "se": round(se, 3), "unweighted_clv": round(float(x["lag_clv_bf"].mean()), 3)}
    w = t.groupby("wallet_id").agg(y=("lag_clv_bf", "mean"), n_test=("lag_clv_bf", "size"))
    w = w.join(sc[["rating", "n"]].rename(columns={"rating": "r", "n": "n_train"}), how="left")
    w = w[(w["n_test"] >= 20) & (w["n_train"] >= 20) & w["r"].notna()]
    out["rank_corr"] = round(float(w["r"].rank().corr(w["y"].rank())), 4) if len(w) > 20 else None
    out["rank_wallets"] = int(len(w))
    out["roles"] = sc["role"].value_counts().to_dict()
    if prm.get("life") == "perbet":
        out["eb"] = {k: round(v, 3) for k, v in sc.attrs.get("eb", {}).items()}
    return out


def card_oos(P, src, prices, markets, prm) -> dict:
    """Days 61-90, ratings re-made every run. CLV we could copy: for every market the card scored (first
    appearance, the side the model pushes toward), the line move from our run to the close, weighted by the push
    (primary), and the confidence-50 picks."""
    from .signal import analyse, one_side
    T = [t for t in runs(P) if t >= SPLIT]
    cards, _ = walk(P, src, prices, prm, run_times=T, log=None)
    if cards.empty:
        return {"picks": 0}
    cards = settle(cards, markets, prices)
    bets = first_bets(cards, lambda c: c["confidence"] >= 50)
    c = one_side(cards)
    push = 100 * (c["p_model"] - c["mid"])
    wm = float(np.sum(push * c["clv_mid"]) / np.sum(push))
    # Game-clustered SE of the push-weighted mean.
    g = (c["gs"].astype(str) + c["sport"].astype(str))
    r = pd.DataFrame({"g": g, "u": push * (c["clv_mid"] - wm)}).groupby("g")["u"].sum()
    se = float(math.sqrt((r ** 2).sum()) / np.sum(push))
    a = analyse(c)
    return {"markets": int(len(c)), "push_weighted_line_move": round(wm, 3), "push_weighted_se": round(se, 3),
            "line_move": a.get("avg_line_move_pts"), "win_minus_mid": a.get("win_minus_mid_pts"),
            "win_minus_mid_se": a.get("win_minus_mid_se"), "roi_all_sides": a.get("roi_all_at_ask_plus_fee"),
            "conf50": {k: summary(bets).get(k) for k in ("picks", "hit_rate", "roi", "clv_entry_vs_close_pts")}}


def first_pass():
    t0 = time.time()
    d = load()
    P = prepare(d)
    src = d["sources"]
    prices = Prices(d["mkt_prices"], d["markets"])
    log = lambda *a: print(f"[{time.time() - t0:6.0f}s]", *a, flush=True)  # noqa: E731
    groups = copy_groups(P, SPLIT)
    log("copy groups:", len(set(groups.values())), "groups,", len(groups), "wallets")
    steps = [("4.1 per-bet starting ratings for all wallets", {"life": "perbet"}),
             ("4.2 per-sport ratings shrunk toward overall", {"per_sport": True}),
             ("4.3 bets weighted by stake vs usual (cap 3x)", {"bet_weight": "relative"}),
             ("4.4 copy groups count once", {"groups": groups}),
             ("4.5 fade only below minus the full spread", {"fade_min_clv": 2.0})]
    current = {**DEFAULT, "clv_weight": 0.9}   # ask 1 moved the split to 90/10; each change is tested on top of it
    res = {"baseline": {"followed": followed_clv(P, src, current), "card": card_oos(P, src, prices, d["markets"], current)}}
    log("baseline", json.dumps(res["baseline"], default=str))
    best = res["baseline"]
    for name, change in steps:
        cand = {**current, **change}
        r = {"followed": followed_clv(P, src, cand), "card": card_oos(P, src, prices, d["markets"], cand)}
        # Keep a change only if the CLV we could copy (push-weighted line move after our run, days 61-90) goes up.
        a, b = r["card"].get("push_weighted_line_move"), best["card"].get("push_weighted_line_move")
        keep = a is not None and b is not None and a > b
        r["kept"] = bool(keep)
        res[name] = r
        log(name, "kept" if keep else "dropped", json.dumps(r, default=str)[:1500])
        if keep:
            current, best = cand, r
    # Fades on their own: the card with only fades pushing.
    fades_only = {**current, "tail_weight": 0.0, "light_weight": 0.0}
    res["fades_on_their_own"] = {"card": card_oos(P, src, prices, d["markets"], fades_only),
                                 "followed": followed_clv(P, src, current)["fades"]}
    log("fades on their own", json.dumps(res["fades_on_their_own"], default=str))
    fo = res["fades_on_their_own"]["card"]
    # Fades add value only if the side they push us to beats our costs after our run, not just the mid.
    if not fo.get("markets") or (fo.get("push_weighted_line_move") or 0) <= 0:
        current = {**current, "fade_weight": 0.0}
        res["fade_weight"] = 0.0
    final = {k: v for k, v in current.items() if k != "groups"}
    final["groups"] = bool(current.get("groups"))
    res["final_params"] = final
    res["final"] = {"followed": followed_clv(P, src, current), "card": card_oos(P, src, prices, d["markets"], current)}
    RES.mkdir(exist_ok=True)
    (RES / "ask4_split90_days61_90.json").write_text(json.dumps(res, indent=1, default=str))
    log("final", json.dumps(res["final"], default=str))


def main():
    from .paired import Walks, compare, sides
    t0 = time.time()
    log = lambda *a: print(f"[{time.time() - t0:6.0f}s]", *a, flush=True)  # noqa: E731
    w = Walks(log)
    groups = copy_groups(w.P, SPLIT)
    base = dict(DEFAULT)
    cur = w.get("live_w06", base)
    steps = [("4.1 per-bet starting ratings for all wallets", "w06_perbet", {"life": "perbet"}),
             ("4.2 per-sport ratings shrunk toward overall", "w06_sport", {"per_sport": True}),
             ("4.3 bets weighted by stake vs usual (cap 3x)", "w06_relative", {"bet_weight": "relative"}),
             ("4.4 copy groups count once", "w06_groups", {"groups": groups}),
             ("4.5 fade only below minus the full spread", "w06_fade2", {"fade_min_clv": 2.0})]
    res = {"rule": "keep if the 90-day paired line move gains 1+ standard error and win-minus-mid loses under 2",
           "base": "clv_weight 0.6, lifetime start (adjusted)", "copy_groups": len(set(groups.values())),
           "copy_group_wallets": len(groups)}
    suffix = ""
    for label, name, change in steps:
        cand = {**base, **change}
        cc = w.get(name + suffix, cand)
        r = compare(cur, cc)
        lm, wm = r["all_90"]["line_move"], r["all_90"]["win_minus_mid"]
        r["kept"] = bool(lm["diff"] > 0 and lm["share_B_better"] >= 0.84 and wm["diff"] > -2 * wm["diff_se"])
        res[label] = r
        log(label, "KEPT" if r["kept"] else "dropped", json.dumps(r["all_90"]))
        if r["kept"]:
            base, cur, suffix = cand, cc, suffix + "_" + name
    # Fades on their own (tails and lighter tails weighted 0), and the card with them against without them.
    s = sides(w.get("fades_only" + suffix, {**base, "tail_weight": 0.0, "light_weight": 0.0}))
    push = 100 * (s["p_model"] - s["mid"])
    g = s["gs"].astype(str) + s["sport"].astype(str)
    lm = float(np.sum(push * s["clv_mid"]) / np.sum(push))
    u = pd.DataFrame({"g": g, "u": push * (s["clv_mid"] - lm)}).groupby("g")["u"].sum()
    res["fades_on_their_own"] = {
        "markets": int(len(s)), "push_weighted_line_move": round(lm, 3),
        "se": round(float(np.sqrt((u ** 2).sum()) / np.sum(push)), 3),
        "avg_cost_over_mid_pts": round(float((100 * (s["cost"] - s["mid"])).mean()), 2),
        "roi_all_sides": round(float(np.nanmean(s["profit"])), 4)}
    res["with_fades_vs_without"] = compare(w.get("no_fades" + suffix, {**base, "fade_weight": 0.0}), cur)
    log("fades", json.dumps(res["fades_on_their_own"]), json.dumps(res["with_fades_vs_without"]["all_90"]))
    # The ask: if fades add nothing, their weight goes to 0. They add something only if the card with them beats the
    # card without them by the same bar as the changes above.
    fv = res["with_fades_vs_without"]["all_90"]["line_move"]
    if not (fv["diff"] > 0 and fv["share_B_better"] >= 0.84):
        base = {**base, "fade_weight": 0.0}
    res["fade_weight"] = base.get("fade_weight", 0.5)
    res["final_params"] = {k: (bool(v) if k == "groups" else v) for k, v in base.items()}
    RES.mkdir(exist_ok=True)
    (RES / "ask4_paired.json").write_text(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()
