"""The card (dash.best_bets) as of a past run, and the walk-forward loop over every nightly run."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .wf import DAY, HOUR, Prices, logit, role_ranks, score_asof, sigmoid

CARD_H = 36
MIN_LEAD_S = 1800

# What we pay above the mid: half the usual spread plus a little drift and slippage, in probability points.
# From the live order books on 11 Dec: main-sport sides and totals trade at a 1c spread, college basketball ~3c,
# esports maps and BTTS far wider.
WIDE = {"cbb": 0.02, "cwbb": 0.02}
WIDE_TYPES = {"child_moneyline": 0.03, "map_handicap": 0.03, "both_teams_to_score": 0.03}
BASE_HALF = 0.01


def half_spread(sport: str, mtype: str, extra: float = 0.0) -> float:
    return max(BASE_HALF, WIDE.get(sport, 0), WIDE_TYPES.get(mtype, 0)) + extra


def card_at(T: int, P: pd.DataFrame, sc: pd.DataFrame, prices: Prices, prm: dict) -> pd.DataFrame:
    """Every side the live card would score at run T, with the model's numbers (one row per side)."""
    roles = sc[sc["role"].isin(["tail", "light_tail", "fade"]) & sc["rating"].notna()]
    if prm.get("max_tail_rank") is not None:
        # Ask 6: only the best-rated tails count (rank 1 = the highest rating); light tails and fades unchanged.
        roles = roles[(roles["role"] != "tail") | (roles["role_rank"] <= prm["max_tail_rank"])]
    if prm.get("exclude_wallets") is not None:
        roles = roles[~roles.index.isin(prm["exclude_wallets"])]
    E = T + int(prm.get("entry_offset_h", 0)) * HOUR   # when we read the price and buy
    pos = P[(P["first_at"] < T) & (P["gs"] > E + MIN_LEAD_S) & (P["gs"] <= T + CARD_H * HOUR)
            & P["wallet_id"].isin(roles.index)]
    if prm.get("strict_positions"):
        # Only positions fully built before the run: stake and average price are exactly what we could see.
        pos = pos[pos["last_at"] < T]
    if prm.get("sell_filter"):
        pos = pos[pos["sell_shares"] < 0.5 * pos["buy_shares"]]
    if pos.empty:
        return pd.DataFrame()
    pos = pos.join(roles[["role", "rating", "median_stake", "role_rank"]], on="wallet_id")
    own = np.array([prices.mid(c, E, int(o)) for c, o in zip(pos["condition_id"], pos["outcome_index"])])
    pos = pos.assign(own=np.where(np.isnan(own), pos["avg_price"], own))
    r = pos["rating"]
    sgn = np.sign(r)
    moved = np.maximum(0, sgn * 100 * (pos["own"] - pos["avg_price"]))
    half = np.select([pos["role"] == "fade", pos["role"] == "light_tail"],
                     [prm.get("fade_weight", 0.5), prm.get("light_weight", 0.5)], prm.get("tail_weight", 1.0))
    sport_r = sc.attrs.get("sport_rating")
    if prm.get("per_sport") and sport_r is not None:
        # Ask 4.2: a wallet's rating in this sport, shrunk toward its overall rating.
        key = pd.MultiIndex.from_arrays([pos["wallet_id"], pos["sport"]])
        rs = sport_r.reindex(key).values
        r = pd.Series(np.where(np.isnan(rs), pos["rating"].values, rs), index=pos.index)
        sgn = np.sign(r)
        moved = np.maximum(0, sgn * 100 * (pos["own"] - pos["avg_price"]))
    stake = pos["buy_usdc"].round()
    med = pos["median_stake"].round()
    conv = np.minimum(3, (stake / med.where(med > 0)).fillna(1.0))
    if prm.get("conviction") is False:
        conv = pd.Series(1.0, index=pos.index)   # ask 6: every position counts the same, whatever its stake
    pos = pos.assign(push=sgn * np.maximum(0, r.abs() - moved) * half * conv * prm.get("push_scale", 1.0))
    pos = pos.assign(p0=np.where(pos["outcome_index"] == 0, pos["push"], 0.0),
                     p1=np.where(pos["outcome_index"] == 1, pos["push"], 0.0))
    per = pos.groupby(["condition_id", "wallet_id"]).agg(p0=("p0", "sum"), p1=("p1", "sum"), role=("role", "first"),
                                                         rank=("role_rank", "min")).reset_index()
    mkt = pos.groupby("condition_id").agg(sport=("sport", "first"), market_type=("market_type", "first"),
                                          gs=("gs", "first"), fee_rate=("fee_rate", "first"))
    mkt["mid0"] = [prices.mid(c, E, 0) for c in mkt.index]
    per = per.join(mkt["mid0"], on="condition_id")
    var = per["mid0"] * (1 - per["mid0"])
    per["s0"] = np.clip((per["p0"] - per["p1"]) / 100 / var, -0.15, 0.15)
    groups = prm.get("groups")
    if groups:
        # Ask 4.4: wallets that bet as one (same side within minutes, again and again) count once: the group's push
        # is its members' average, and it counts once toward "tails for".
        per["g"] = [groups.get(w, f"w{w}") for w in per["wallet_id"]]
        per["is_tail"] = per["role"] == "tail"
        per = per.groupby(["condition_id", "g"]).agg(
            p0=("p0", "mean"), p1=("p1", "mean"), s0=("s0", "mean"), rank=("rank", "min"), mid0=("mid0", "first"),
            any_tail=("is_tail", "any"), role=("role", "first")).reset_index()
        per["role"] = np.where(per["any_tail"], "tail", per["role"])
    tail = per["role"] == "tail"
    fade = per["role"] == "fade"
    top = tail & (per["rank"] <= 20)
    agg = per.assign(t0=tail & (per["p0"] > 0), t1=tail & (per["p1"] > 0), f0=fade & (per["p1"] < 0),
                     f1=fade & (per["p0"] < 0), a0=top & (per["p1"] > 0), a1=top & (per["p0"] > 0),
                     for0=per["s0"] > 0, for1=per["s0"] < 0).groupby("condition_id").agg(
        s_raw0=("s0", "sum"), tails0=("t0", "sum"), tails1=("t1", "sum"), fades0=("f0", "sum"), fades1=("f1", "sum"),
        against0=("a0", "any"), against1=("a1", "any"), n_wallets=("s0", "size"), nfor0=("for0", "sum"),
        nfor1=("for1", "sum"))
    m = mkt.join(agg)
    m = m[m["mid0"].notna()]
    out = []
    for oi in (0, 1):
        o = 1 - oi
        mid = m["mid0"] if oi == 0 else 1 - m["mid0"]
        s_raw = m["s_raw0"] if oi == 0 else -m["s_raw0"]
        side = pd.DataFrame({"T": T, "condition_id": m.index, "outcome_index": oi, "sport": m["sport"].values,
                             "market_type": m["market_type"].values, "gs": m["gs"].values, "mid": mid.values,
                             "fee_rate": m["fee_rate"].fillna(0).values, "s_raw": s_raw.values,
                             "tails_for": m[f"tails{oi}"].values, "fades_other": m[f"fades{oi}"].values,
                             "sharp_against": m[f"against{oi}"].values, "n_wallets": m["n_wallets"].values,
                             "n_for": m[f"nfor{oi}"].values, "n_against": m[f"nfor{o}"].values})
        out.append(side)
    c = pd.concat(out, ignore_index=True)
    c = c[(c["mid"] > 0.02) & (c["mid"] < 0.98)].copy()
    c["s"] = np.clip(c["s_raw"], -0.35, 0.35)
    c["p_model"] = sigmoid(logit(c["mid"]) + c["s"])
    hs = np.array([half_spread(sp, mt, prm.get("extra_spread", 0.0)) for sp, mt in zip(c["sport"], c["market_type"])])
    c["ask"] = np.minimum(0.99, c["mid"] + hs)
    c["cost"] = c["ask"] + c["fee_rate"] * c["ask"] * (1 - c["ask"])
    c["edge"] = c["p_model"] - c["cost"]
    pts = (np.minimum(5.0, 100 * c["edge"] / 0.75) + np.select([c["tails_for"] >= 5, c["tails_for"] >= 3], [2, 1], 0)
           + (c["fades_other"] > 0).astype(int) - 2 * c["sharp_against"].astype(int))
    c["points"] = np.where(c["edge"] > 0, np.clip(pts, 0, 10), np.nan)
    c["confidence"] = np.where(c["edge"] > 0, np.floor(10 * c["points"].fillna(0)), -1).astype(int)
    c["kelly"] = np.where(c["edge"] > 0, c["edge"] / (1 - c["cost"]), 0.0)
    return c.reset_index(drop=True)


def runs(P: pd.DataFrame, first_day: str = "2026-09-12", last_day: str = "2026-12-10") -> list[int]:
    days = pd.date_range(first_day, last_day, freq="D", tz="UTC")
    return [int((d + pd.Timedelta(hours=10)).timestamp()) for d in days]


def walk(P: pd.DataFrame, src: pd.DataFrame, prices: Prices, prm: dict, run_times: list[int] | None = None,
         keep_scores: bool = False, log=print):
    """Cards for every run; returns (cards, scores by run if asked)."""
    cards, scores = [], {}
    for i, T in enumerate(run_times or runs(P)):
        sc = score_asof(P, src, T, prm, future=P)
        sc["role_rank"] = role_ranks(sc)
        if keep_scores:
            scores[T] = sc
        c = card_at(T, P, sc, prices, prm)
        if len(c):
            cards.append(c)
        if log and i % 15 == 0:
            vc = sc["role"].value_counts().to_dict()
            log(f"run {pd.Timestamp(T, unit='s', tz='UTC'):%Y-%m-%d}: tails {vc.get('tail', 0)}, light "
                f"{vc.get('light_tail', 0)}, fades {vc.get('fade', 0)}, card sides {len(c)}")
    cards = pd.concat(cards, ignore_index=True) if cards else pd.DataFrame()
    return cards, scores


def settle(cards: pd.DataFrame, markets: pd.DataFrame, prices: Prices) -> pd.DataFrame:
    """Attach each side's result and closing price."""
    pay = markets.set_index("condition_id")["payouts"].map(
        lambda s: [float(x) for x in s.strip("{}").split(",")] if isinstance(s, str) and s.startswith("{") else None)
    out = cards.copy()
    out["payout"] = [(pay.get(c) or [np.nan, np.nan])[o] if pay.get(c) is not None and len(pay.get(c)) > o
                     else np.nan for c, o in zip(out["condition_id"], out["outcome_index"])]
    cl = np.array([prices.close.get(c, np.nan) for c in out["condition_id"]], dtype=float)
    out["close"] = np.where(out["outcome_index"] == 1, 1 - cl, cl)
    out["clv_mid"] = 100 * (out["close"] - out["mid"])     # line move after our run, in points
    out["clv_ask"] = 100 * (out["close"] - out["ask"])     # our entry (ask) against the close
    out["profit"] = out["payout"] / out["cost"] - 1        # per $1 staked
    return out


def first_bets(cards: pd.DataFrame, rule) -> pd.DataFrame:
    """Each side once: the first run whose card passes the rule (as the paper log does)."""
    c = cards[rule(cards)].sort_values(["T"])
    return c.drop_duplicates(["condition_id", "outcome_index"], keep="first")
