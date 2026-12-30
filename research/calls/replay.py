"""The forecast's calls on past games, worked out with the code the live scan and the weekly refit run.

    python -m research.calls.replay [--store DIR]

Walk-forward over the games of September 7 to December 24, 2026: every two weeks the trees are learned on the games that had
started, and call the two weeks after. Their inputs don't look ahead either (sbmodel/forecast_learn.py). It prints, for the
games the study was built on (to October 31) and the ones it looked at once (RESULTS.md):

- week by week, what the calls of a cent or more said, and how far the price went that way by the start;
- what a buy resting at the best bid on the call's side would have got by the start: put in at each bet scan and standing until
  the next, for the 18 scans a day the study was made with and for today's (sbmodel/schedule.py), or put in again every 10
  minutes; by how strong the call is, by sport and by the hours left. The first in line has filled once anyone sells at our
  price, the last once a trade goes below it. A side counts once, at its first fill.

± is one standard error, by game. The trades are the ones on the repository's `forecast` release, downloaded if the folder has
none. It takes about 4 minutes and 8 GB of memory.
"""
from __future__ import annotations

import argparse
import logging
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from sbmodel import forecast_inputs as F
from sbmodel import forecast_learn as L
from sbmodel import forecast_store
from sbmodel.forecast import UNIT, fills
from sbmodel.release import Release
from sbmodel.rulerecord import clustered
from sbmodel.schedule import SCANS, TORONTO

FIRST_DAY, LAST_DAY = date(2026, 9, 7), date(2026, 12, 24)
START = 1785110400                       # July 27: the first trades that teach
FIRST, NEWER, END = 1788739200, 1793491200, 1798174800        # September 7; November 1; the end of December 24 in Toronto
STEP_DAYS = 14
STUDY_SCANS = [(2, 41), (6, 41), *((hour, 50) for hour in range(7, 22)), (22, 41)]      # the bet scans until December 30
ESPORTS = {"cs2", "lol", "dota2", "val", "hok", "mlbb", "ow", "sc2"}
OWN_NAME = {"nba", "nfl", "cfb", "cbb", "mlb", "nhl", "wnba", "ufc"}


def walk(store: Path) -> tuple[L.History, pd.DataFrame]:
    """Every snapshot with a call made before its game: market, time, bid, ask, call (cents, toward outcome 0)."""
    h = L.History(store, until=END)
    L.positions(h)
    worth, _ = L.worth_of_trades(h, START, END)
    D = L.table(h, *L.snapshots(h, START), worth)
    y, gs, call = L.target(h, D), h.gs[D["mi"]], np.full(len(D["mi"]), np.nan)
    for at in range(FIRST, END, STEP_DAYS * L.DAY):
        now = np.flatnonzero((D["t"] >= at) & (D["t"] < at + STEP_DAYS * L.DAY))
        call[now] = L.fit_trees(D["x"], y, D["mi"], np.flatnonzero((gs < at) & np.isfinite(y))).predict(D["x"][now])
        logging.info("called %s", datetime.fromtimestamp(at, TORONTO).date())
    q = pd.DataFrame({"mi": D["mi"], "t": D["t"], "bid": D["bid"].astype(float), "ask": D["ask"].astype(float), "call": call})
    q = q[q.call.notna()].reset_index(drop=True)
    q["gs"], q["ev"], q["hours"] = h.gs[q.mi], h.M["ev"][q.mi], (h.gs[q.mi] - q.t) / 3600
    sport = h.m.sport.to_numpy(str)[q.mi]
    q["group"] = np.select([np.isin(sport, list(ESPORTS)), np.isin(sport, list(F.TENNIS)), np.isin(sport, list(OWN_NAME))],
                           ["esports", "tennis", sport], "soccer and the rest")
    return h, q


def weeks(h: L.History, q: pd.DataFrame) -> None:
    moved = np.clip(100 * (h.close[q.mi] - (q.bid + q.ask) / 2), -12, 12) * np.sign(q.call)
    d = q.assign(said=q.call.abs(), moved=moved, week=(q.gs - FIRST) // L.WEEK)[(q.call.abs() >= 1) & moved.notna()]
    d = d.groupby(["week", "mi"]).agg(ev=("ev", "first"), said=("said", "mean"), moved=("moved", "mean")).reset_index()
    print("calls of a cent or more, by the week of the game: markets, what they said, how far the price went that way")
    for week, z in d.groupby("week"):
        mean, se, _ = clustered(list(z.moved), list(z.ev))
        print(f"  {FIRST_DAY + timedelta(weeks=int(week))}  {len(z):5}  {z.said.mean():.2f}  {mean:+.2f} ±{se:.2f}")


def scan_marks(scans) -> np.ndarray:
    """The 10-minute mark each bet scan's call is read at. scans: the hour and minute of each, in Toronto."""
    days = [FIRST_DAY + timedelta(days=i) for i in range((LAST_DAY - FIRST_DAY).days + 3)]
    at = sorted(int(datetime(d.year, d.month, d.day, *hm, tzinfo=TORONTO).timestamp()) for d in days for hm in scans)
    return np.array(at) // L.STEP * L.STEP


def buys(h: L.History, q: pd.DataFrame, since, until) -> pd.DataFrame:
    """q's calls as buys at the best bid, resting from `since` until `until` or the start: whether each filled, for the first
    and the last in line, and what it got to the close, in cents a share."""
    side = (q.call.to_numpy() < 0).astype(int)
    ours = np.where(side == 0, q.bid, 1 - q.ask).round(4)
    a, b = h.quotes.upto(q.mi.to_numpy(), since), h.quotes.upto(q.mi.to_numpy(), np.minimum(until, q.gs.to_numpy()) - 1)
    first, last = np.zeros(len(q), bool), np.zeros(len(q), bool)
    for i in np.flatnonzero(b > a):
        k = np.arange(a[i], b[i])
        k = k[~h.tk[k]]                                              # each resting order that traded
        price = h.p0[k] if side[i] == 0 else 1 - h.p0[k]
        got = fills(h.ts[k], price, h.d[k] == (1 if side[i] == 0 else -1), ours[i], np.inf, UNIT)
        first[i], last[i] = got["touch"] is not None, got["below"] is not None
    close = np.where(side == 0, h.close[q.mi], 1 - h.close[q.mi])
    return q.assign(side=side, first=first, last=last, got=100 * (close - ours))


def at_scans(h: L.History, q: pd.DataFrame, scans) -> pd.DataFrame:
    """The calls each bet scan would have read, as buys that stand until the next. They are in 4 minutes after its mark."""
    marks = scan_marks(scans)
    z = q[np.isin(q.t, marks)]
    following = marks[np.minimum(np.searchsorted(marks, z.t) + 1, len(marks) - 1)]
    return buys(h, z, z.t.to_numpy() + 240, following + 240)


def show(name: str, z: pd.DataFrame) -> None:
    out = [f"  {name:28} sides {z.groupby(['mi', 'side']).ngroups:6}"]
    for way in ("first", "last"):
        f = z[z[way] & z.got.notna()].drop_duplicates(["mi", "side"])
        mean, se, _ = clustered(list(f.got), list(f.ev))
        out.append(f"{way} in line {len(f):6} " + (f"{mean:+.2f} ±{se:.2f}" if se is not None else "-"))
    print(" | ".join(out))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", default="forecast-store")
    store = Path(ap.parse_known_args()[0].store)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if not list(store.glob("markets-*.parquet")):
        store.mkdir(parents=True, exist_ok=True)
        forecast_store.download(Release(forecast_store.TAG), store)
    h, q = walk(store)
    weeks(h, q)
    q = q[q.call.abs() >= .5].sort_values("t", kind="stable")
    for how, z in ((f"at the study's {len(STUDY_SCANS)} scans a day", at_scans(h, q, STUDY_SCANS)),
                   (f"at today's {len(SCANS)} scans a day", at_scans(h, q, SCANS)),
                   ("every 10 minutes", buys(h, q, q.t.to_numpy() + 60, q.t.to_numpy() + L.STEP + 60))):     # in a minute after its mark
        for name, p in (("to October 31", z[z.gs < NEWER]), ("from November 1", z[z.gs >= NEWER])):
            print(f"buys {how}, games {name}")
            for least in (.5, 1, 1.5):
                show(f"call of {least:g}c or more", p[p.call.abs() >= least])
            p = p[p.call.abs() >= 1]
            show("1c, 3+ hours out, no tennis", p[(p.hours >= 3) & (p.group != "tennis")])
            for group, g in p.groupby("group"):
                show(f"1c, {group}", g)
            for lo, hi in ((0, 1), (1, 3), (3, 6), (6, 12), (12, 24), (24, 49)):
                show(f"1c, {lo} to {hi} hours out", p[(p.hours >= lo) & (p.hours < hi)])


if __name__ == "__main__":
    main()
