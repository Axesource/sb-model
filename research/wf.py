"""Walk-forward engine: the live wallet scoring (sbmodel/scoring.py) and card (dash.best_bets) re-run as of each
nightly run, using only what was known then. Runs locally on the files in research/data/.

Timeline rules (no look-ahead)
  run time    10:00 UTC every day (the nightly cron; 5 AM Eastern in winter).
  known       a pick counts in a wallet's record at run T once its game started 6+ hours before T (settled and
              priced by then).
  positions   a wallet's position is on the card at T if its first pre-game buy was before T and the game starts
              between T + 30 min and T + 36 h (the card's window). Stake and average price are the final ones
              (a position still building after T is slightly overstated: noted).
  prices      every price is the last history point at or before the time it is read (a point is the price at its
              timestamp): our entry is the mid at T, the close is the last price before the start, a pick's lagged
              price is 10 minutes after its first buy.
"""
from __future__ import annotations

import glob
import math
from pathlib import Path

import numpy as np
import pandas as pd

DATA = Path(__file__).resolve().parent / "data"
MAIN = {"moneyline", "spreads", "totals", "child_moneyline", "map_handicap", "both_teams_to_score"}
EXCLUDE = {"arb_bot", "market_maker", "high_frequency", "flipper", "wash"}
SETTLE_H = 6
HOUR = 3600
DAY = 86400

DEFAULT = dict(
    clv_weight=0.6, shrink_k=150, results_k=1000, min_settled=50, luck_z=1.96,
    life="adjusted",          # none | live (current leaderboard numbers: look-ahead) | adjusted (future tracked P&L removed)
    clv_source="backfill",    # backfill (5-min / hourly history) | db (live table, ~29% coverage)
)
# The model the backtest left live: the 60/40 split kept (research/paired.py), ratings per sport (ask 4.2) and fades
# weighted 0, since they added nothing to the tails (research/ask4.py).
FINAL = {**DEFAULT, "per_sport": True, "fade_weight": 0.0}


def _csv(name):
    files = sorted(glob.glob(str(DATA / f"{name}*.csv.gz")))
    return pd.concat([pd.read_csv(f, low_memory=False) for f in files], ignore_index=True) if files else None


def load() -> dict:
    picks = _csv("picks")
    tokens = _csv("tokens")
    markets = _csv("markets")
    sources = _csv("sources")
    mp = _csv("mkt_prices_")
    pp = _csv("pick_prices_")
    d = dict(picks=picks, tokens=tokens, markets=markets, sources=sources, mkt_prices=mp, pick_prices=pp,
             scores=_csv("scores"), removed=_csv("removed"), price_fetches=_csv("price_fetches"))
    return d


def payouts_of(s):
    if not isinstance(s, str) or not s.startswith("{"):
        return None
    try:
        return [float(x) for x in s.strip("{}").split(",")]
    except ValueError:
        return None


def prepare(d: dict) -> pd.DataFrame:
    """One row per pick with its market, prices (database and backfilled) and the static exclusion kind."""
    p = d["picks"].merge(d["tokens"].rename(columns={"id": "token"}), on="token", how="left")
    m = d["markets"][["condition_id", "sport", "market_type", "line", "gs", "fee_rate", "closed", "payouts",
                      "event_title", "event_slug", "question"]]
    p = p.merge(m, on="condition_id", how="left")
    if d.get("pick_prices") is not None:
        p = p.merge(d["pick_prices"][["wallet_id", "token", "lag_s", "lag_e"]], on=["wallet_id", "token"], how="left")
    mp = d.get("mkt_prices")
    if mp is not None:
        p = p.merge(mp[["condition_id", "close_e", "close_s", "bucket"]], on="condition_id", how="left")
        one = p["outcome_index"] == 1
        for c in ("close_e", "close_s"):
            p.loc[one, c] = 1 - p.loc[one, c]
    p["settled"] = p["settled"].astype(str).str.lower().isin(["t", "true", "1"])
    for c in ("buy_shares", "sell_shares", "buy_usdc", "avg_price", "pnl", "payout", "lag_price", "close_price",
              "lag_clv", "raw_clv"):
        p[c] = pd.to_numeric(p[c], errors="coerce")
    # Backfilled CLV: close and lagged price both from the backfill. A history point is the price at its timestamp
    # (checked: an hourly point equals the 1-minute price at the same second), so the last point at or before a
    # time is what was known then.
    p["lag_bf"] = p.get("lag_s")
    p["close_bf"] = p.get("close_s")
    p["lag_clv_bf"] = 100 * (p["close_bf"] - p["lag_bf"])
    p["raw_clv_bf"] = 100 * (p["close_bf"] - p["avg_price"])
    p["kind"] = kinds(p, "lag_price")
    p["kind_bf"] = kinds(p, "lag_bf")
    p["gs"] = pd.to_numeric(p["gs"], errors="coerce")
    p = p[p["gs"].notna()].copy()
    p["gs"] = p["gs"].astype(np.int64)
    return p


def kinds(p: pd.DataFrame, lag_col: str) -> np.ndarray:
    buy = p["buy_shares"].fillna(0)
    sell = p["sell_shares"].fillna(0)
    k = np.full(len(p), "ok", dtype=object)
    empty = (buy <= 0).values
    flipped = (~empty) & ((sell / buy.where(buy > 0)) > 0.5).values
    lag = p[lag_col] if lag_col in p else pd.Series(np.nan, index=p.index)
    off = (~empty) & (~flipped) & (lag.notna() & ((p["avg_price"] - lag).abs() >= 0.25)).values
    near = (~empty) & (~flipped) & (~off) & (p["avg_price"] >= 0.97).values
    side = (~empty) & (~flipped) & (~off) & (~near) & (~p["market_type"].isin(MAIN)).values
    k[empty] = "empty"
    k[flipped] = "flipped"
    k[off] = "off_market"
    k[near] = "near_certain"
    k[side] = "side_market"
    return k


def score_asof(P: pd.DataFrame, src: pd.DataFrame, T: int | None, prm: dict, future: pd.DataFrame | None = None):
    """Per-wallet scores as sbmodel.scoring.score_wallet computes them, from the picks known at T (all if None).
    Returns a DataFrame indexed by wallet_id."""
    bf = prm.get("clv_source", "backfill") == "backfill"
    kcol = "kind_bf" if bf else "kind"
    clv_col, raw_col = ("lag_clv_bf", "raw_clv_bf") if bf else ("lag_clv", "raw_clv")
    K = P if T is None else P[P["gs"] + SETTLE_H * HOUR <= T]
    w = K["wallet_id"]
    n_all = K.groupby(w).size()
    kc = K.groupby([w, K[kcol]]).size().unstack(fill_value=0)
    for c in ("near_certain", "flipped", "off_market"):
        if c not in kc:
            kc[c] = 0
    cc = K.groupby([w, K["condition_id"]]).size()
    mm = (cc > 1).groupby(level=0).mean()
    C = K[K[kcol] == "ok"]
    med = C.groupby("wallet_id")["buy_usdc"].median()
    if prm.get("bet_weight") == "relative":
        # Ask 4.3: each bet counts by its stake against the wallet's usual (median) stake, capped at 3x, instead of
        # by its dollars (results) or equally (CLV).
        rel = (C["buy_usdc"] / C["wallet_id"].map(med)).clip(upper=3.0).fillna(1.0)
        C = C.assign(cw=rel)
    else:
        C = C.assign(cw=1.0)
    S = C[C["settled"]]
    gS = S.groupby("wallet_id")
    staked = gS["buy_usdc"].sum()
    sumsq = (S["buy_usdc"] ** 2).groupby(S["wallet_id"]).sum()
    pnl = gS["pnl"].sum()
    shares = gS["buy_shares"].sum()
    wins = (S["payout"] == 1.0).groupby(S["wallet_id"]).sum()
    pushes = (S["payout"] == 0.5).groupby(S["wallet_id"]).sum()
    n_settled = gS.size()
    # Per-bet results in cents per share, and their weights.
    S = S.assign(ps=100 * S["pnl"] / S["buy_shares"].where(S["buy_shares"] > 0))
    sw = S["cw"].groupby(S["wallet_id"]).sum()
    sw2 = (S["cw"] ** 2).groupby(S["wallet_id"]).sum()
    ps_w = (S["cw"] * S["ps"]).groupby(S["wallet_id"]).sum() / sw.where(sw > 0)
    L = C[C[clv_col].notna()]
    lw = L["cw"].groupby(L["wallet_id"]).sum()
    lw2 = (L["cw"] ** 2).groupby(L["wallet_id"]).sum()
    n = L.groupby("wallet_id").size()
    lag = (L["cw"] * L[clv_col]).groupby(L["wallet_id"]).sum() / lw
    dev2 = (L["cw"] ** 2 * (L[clv_col] - L["wallet_id"].map(lag)) ** 2).groupby(L["wallet_id"]).sum()
    if prm.get("bet_weight") == "relative":
        n_clv_eff = lw ** 2 / lw2
        se_w = np.sqrt(dev2) / lw * np.sqrt(n / (n - 1).where(n > 1))
        sd = se_w * np.sqrt(n)
    else:
        n_clv_eff = n.astype(float)
        sd = L.groupby("wallet_id")[clv_col].std(ddof=1)
    raw = C[C[raw_col].notna()].groupby("wallet_id")[raw_col].mean()
    out = pd.DataFrame({"n_all": n_all}).join(kc[["near_certain", "flipped", "off_market"]], how="left")
    out["mm"] = mm
    out = out.join(pd.DataFrame({"staked": staked, "sumsq": sumsq, "pnl": pnl, "shares": shares, "wins": wins,
                                 "pushes": pushes, "n_settled": n_settled, "n": n, "lag_clv": lag, "sd": sd,
                                 "raw_clv": raw, "median_stake": med, "n_clv_eff": n_clv_eff, "ps_bet": ps_w,
                                 "res_eff": sw ** 2 / sw2.where(sw2 > 0)}), how="left")
    for c in ("staked", "sumsq", "pnl", "shares", "wins", "pushes", "n_settled", "n", "n_clv_eff", "res_eff"):
        out[c] = out[c].fillna(0)
    out["se"] = out["sd"] / np.sqrt(out["n"].where(out["n"] > 1))
    out["n_eff"] = np.where(out["staked"] > 0, out["staked"] ** 2 / out["sumsq"].where(out["sumsq"] > 0), 0.0)
    s = src.set_index("id")
    out["capped"] = s["sync_capped"].reindex(out.index).astype(str).str.lower().isin(["t", "true"]).values
    out["roi"] = out["pnl"] / out["staked"].where(out["staked"] > 0)
    # Lifetime starting rating.
    mode = prm.get("life", "adjusted")
    # The lifetime record still decides who is a lighter tail when the rating no longer starts from it (perbet).
    life_src = mode if mode in ("none", "live", "adjusted") else "adjusted"
    lb_pnl = s["lb_pnl"].reindex(out.index)
    lb_vol = s["lb_vol"].reindex(out.index)
    if life_src == "adjusted" and future is not None and T is not None:
        # Remove the tracked bets that settle after T from the leaderboard's all-time numbers.
        F = future[future["gs"] + SETTLE_H * HOUR > T]
        F = F[F["settled"]]
        lb_pnl = lb_pnl - F.groupby("wallet_id")["pnl"].sum().reindex(out.index).fillna(0)
        lb_vol = lb_vol - F.groupby("wallet_id")["buy_usdc"].sum().reindex(out.index).fillna(0)
    life_edge = pd.Series(0.0, index=out.index)
    proven = pd.Series(False, index=out.index)
    if life_src != "none":
        ok = lb_pnl.notna() & lb_vol.notna() & (lb_vol != 0) & (out["staked"] > 0) & (out["shares"] > 0)
        pre_pnl = lb_pnl - out["pnl"]
        pre_vol = lb_vol - out["staked"]
        ok2 = ok & (pre_vol > 0)
        m_life = out["n_eff"] * pre_vol / out["staked"]
        le = 100 * pre_pnl / pre_vol * (out["staked"] / out["shares"]) * m_life / (m_life + prm["results_k"])
        life_edge = le.where(ok2, 0.0).fillna(0.0)
        proven = ok & (lb_pnl > 0) & (life_edge > 0)
    out["life_edge"] = life_edge
    out["proven"] = proven
    # Flags and role.
    na = out["n_all"].clip(lower=1)
    flags = pd.DataFrame(index=out.index)
    flags["arb_bot"] = out["near_certain"].fillna(0) / na > 0.5
    flags["flipper"] = out["flipped"].fillna(0) / na > 0.5
    flags["wash"] = (out["off_market"].fillna(0) >= 5) & (out["off_market"].fillna(0) / na >= 0.1)
    flags["market_maker"] = out["mm"].fillna(0) > 0.25
    flags["high_frequency"] = out["capped"]
    excl = flags.any(axis=1)
    z = prm["luck_z"]
    se_ok = out["se"].notna() & (out["se"] > 0)
    beat = se_ok & (out["lag_clv"] > z * out["se"])
    lose = se_ok & (out["lag_clv"] < -z * out["se"])
    if prm.get("fade_min_clv") is not None:
        # Ask 4.5: a fade must also lose more than the full spread to the close.
        lose = lose & (out["lag_clv"] < -prm["fade_min_clv"])
    role = np.select(
        [excl, out["n"] < prm["min_settled"], beat & (out["pnl"] > 0), beat & proven,
         lose & (out["pnl"] < 0) & out["raw_clv"].notna() & (out["raw_clv"] < 0)],
        ["excluded", "thin", "tail", "light_tail", "fade"], default="neutral")
    out["role"] = role
    k, kr = prm["shrink_k"], prm["results_k"]
    ne = out["n_clv_eff"]
    if prm.get("bet_weight") == "relative":
        res_raw, res_n = out["ps_bet"], out["res_eff"]
    else:
        res_raw = 100 * out["pnl"] / out["shares"].where(out["shares"] > 0)
        res_n = out["n_eff"]
    out["shrunk_edge"] = out["lag_clv"] * ne / (ne + k)
    out["results_edge"] = res_raw * res_n / (res_n + kr)
    if mode == "perbet":
        # Ask 4.1: every wallet starts at the average bettor (pooled per-bet CLV and per-bet results of all wallets
        # known at T) and its own per-bet record moves it by its number of bets. How far is set by the data
        # (empirical Bayes: noise within a wallet against the spread of true skill between wallets).
        res_n = out["res_eff"] if prm.get("bet_weight") == "relative" else out["n_settled"]
        sd_res = S.groupby("wallet_id")["ps"].std(ddof=1).reindex(out.index)
        mu_clv, k_clv = eb_prior(out["lag_clv"], ne, out["sd"])
        mu_res, k_res = eb_prior(out["ps_bet"], res_n, sd_res)
        out.attrs["eb"] = {"mu_clv": mu_clv, "k_clv": k_clv, "mu_res": mu_res, "k_res": k_res}
        clv_part = mu_clv + (out["lag_clv"] - mu_clv) * ne / (ne + k_clv)
        res_part = mu_res + (out["ps_bet"].fillna(mu_res) - mu_res) * res_n / (res_n + k_res)
        out["shrunk_edge"] = clv_part
        out["results_edge"] = res_part
    else:
        clv_part = out["shrunk_edge"] + out["life_edge"] * k / (ne + k)
        res_part = out["results_edge"].fillna(0.0) + out["life_edge"] * kr / (res_n + kr)
    out["clv_part"] = clv_part
    out["res_part"] = res_part
    wgt = prm["clv_weight"]
    rating = wgt * clv_part + (1 - wgt) * res_part
    fade_rating = out["lag_clv"] * ne / (ne + k)
    rating = rating.where(out["role"] != "fade", fade_rating)
    out["rating"] = rating.where(out["lag_clv"].notna())
    out["flags"] = flags.apply(lambda r: ",".join(c for c in flags.columns if r[c]), axis=1) if len(flags) else ""
    if prm.get("per_sport"):
        out.attrs["sport_rating"] = sport_ratings(L, S, out, clv_col, prm)
    return out


def sport_ratings(L: pd.DataFrame, S: pd.DataFrame, out: pd.DataFrame, clv_col: str, prm: dict) -> pd.Series:
    """Ask 4.2: each wallet's rating per sport, its sport record shrunk toward its overall rating
    (index: wallet_id, sport)."""
    k, kr, wgt = prm.get("sport_k", prm["shrink_k"]), prm["results_k"], prm["clv_weight"]
    a = L.assign(x=L["cw"] * L[clv_col]).groupby(["wallet_id", "sport"]).agg(x=("x", "sum"), w=("cw", "sum"),
                                                                             w2=("cw", lambda v: (v ** 2).sum()))
    a["mean"] = a["x"] / a["w"]
    a["n"] = a["w"] ** 2 / a["w2"]
    b = S.assign(x=S["cw"] * S["ps"]).groupby(["wallet_id", "sport"]).agg(x=("x", "sum"), w=("cw", "sum"),
                                                                          w2=("cw", lambda v: (v ** 2).sum()))
    b["mean"] = b["x"] / b["w"]
    b["n"] = b["w"] ** 2 / b["w2"]
    idx = a.index.union(b.index)
    wid = idx.get_level_values(0)
    cp = out["clv_part"].reindex(wid).values
    rp = out["res_part"].reindex(wid).values
    am, an = a["mean"].reindex(idx).values, a["n"].reindex(idx).fillna(0).values
    bm, bn = b["mean"].reindex(idx).values, b["n"].reindex(idx).fillna(0).values
    clv_s = np.where(np.isnan(am), cp, cp + (am - cp) * an / (an + k))
    res_s = np.where(np.isnan(bm), rp, rp + (bm - rp) * bn / (bn + kr))
    r = wgt * clv_s + (1 - wgt) * res_s
    fade = (out["role"] == "fade").reindex(wid).values
    fr = out["rating"].reindex(wid).values
    r = np.where(fade, np.where(np.isnan(am), fr, fr + (am - fr) * an / (an + k)), r)
    return pd.Series(r, index=idx)


def eb_prior(mean: pd.Series, n: pd.Series, sd: pd.Series, min_n: int = 20):
    """Population mean and shrinkage constant k (= within-wallet variance / between-wallet variance of true means),
    by the method of moments over wallets with min_n+ bets: shrunk = mu + (x - mu) * n / (n + k)."""
    d = pd.DataFrame({"x": mean, "n": n, "sd": sd}).dropna()
    d = d[d["n"] >= min_n]
    if len(d) < 30:
        return 0.0, 1e9
    w = d["n"] / d["n"].sum()
    mu = float((w * d["x"]).sum())
    sig2 = float((w * d["sd"] ** 2).sum())
    var_between = float((w * (d["x"] - mu) ** 2).sum())
    noise = float((w * d["sd"] ** 2 / d["n"]).sum())
    tau2 = max(var_between - noise, 1e-6)
    return mu, max(sig2 / tau2, 1.0)


def role_ranks(sc: pd.DataFrame) -> pd.Series:
    key = np.where(sc["role"] == "fade", sc["rating"], -sc["rating"])
    tmp = sc.assign(_k=key).reset_index().sort_values(["role", "_k", "wallet_id"])
    tmp["rank"] = tmp.groupby("role").cumcount() + 1
    return tmp.set_index("wallet_id")["rank"].reindex(sc.index)


# ---- prices ------------------------------------------------------------------------------------------------

class Prices:
    """Mid of a market's outcome-0 token at whole hours in the 72 hours before its start (last point at or before)."""

    def __init__(self, mp: pd.DataFrame, markets: pd.DataFrame):
        gs = markets.set_index("condition_id")["gs"]
        self.top = {}
        self.hours = {}
        self.close = {}
        for r in mp.itertuples(index=False):
            if not isinstance(r.hours_s, str):
                continue
            g = gs.get(r.condition_id)
            if g is None or pd.isna(g):
                continue
            g = int(g)
            self.top[r.condition_id] = g - g % HOUR
            self.hours[r.condition_id] = [float(v) if v not in ("", "None") else np.nan for v in r.hours_s.split(";")]
            self.close[r.condition_id] = r.close_s

    def mid(self, cond: str, t: int, outcome_index: int):
        top = self.top.get(cond)
        if top is None:
            return np.nan
        k = (top - t) // HOUR
        if k < 0 or k >= len(self.hours[cond]) or (top - t) % HOUR:
            return np.nan
        v = self.hours[cond][k]
        return v if outcome_index == 0 else 1 - v


def logit(p):
    return np.log(p / (1 - p))


def sigmoid(x):
    return 1 / (1 + np.exp(-x))
