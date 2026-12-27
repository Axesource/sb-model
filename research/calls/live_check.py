"""The live code on games nobody had looked at, then the first model (research/job.txt "calls.live_check", run on Dec 26 and 27).

A. A model learned from the tape alone: on Dec 26 its games started before December 25, 12:00 UTC, on Dec 27 before 09:00 UTC the
   day before.
B. The games since, read from the public feeds as a scan reads them. At every whole hour from the tape's end, or from where the
   check before ended (LOOKED_AT), the calls a scan would have made then (sbmodel/forecast.py), against where the prices went by
   the start; and the paper buys it would have wanted, resting for an hour at the bid the trades showed.
C. The refit with those games in, published on the `forecast` release if there is no model there yet.
D. The forecast for the coming games with that model: how long it takes and what it would do. It writes nothing and names no bet.
"""
from __future__ import annotations

import logging
import math
import time
from pathlib import Path

import numpy as np

from sbmodel import forecast, forecast_feed, forecast_learn, forecast_store
from sbmodel.client import PolymarketClient
from sbmodel.release import Release
from sbmodel.rulerecord import clustered

from ..common import emit

HOUR = 3600
LOOKED_AT = 1798297200            # Dec 26, 15:00 UTC: the first check ended there


def summed(values: list[tuple]) -> dict:
    """(value, game) pairs: the mean and its error by game."""
    mean, se, games = clustered([v for v, _ in values], [g for _, g in values])
    return {"n": len(values), "games": games, "mean": mean and round(mean, 2), "se": se and round(se, 2)}


def replay(client, model: forecast.Model, end: int, now: int) -> None:
    t0 = time.time()
    ms = forecast_feed.markets(client, end, now - 600, closed=(True, False))
    rows = forecast_feed.trades(client, ms)
    whole = forecast.Tape(ms, rows)
    emit("REPLAY_READ", {"markets": len(ms), "trades": len(rows), "seconds": round(time.time() - t0)})
    close = [whole.close(i, 0) for i in range(len(ms))]
    prm, moves, slope, fills = dict(forecast.DEFAULTS), {}, [], {"touch": {}, "below": {}}
    for at in range(end, now, HOUR):
        ahead = {i for i, m in enumerate(ms) if at < m["gs"] <= at + forecast.AHEAD_HOURS * HOUR}
        sub, back = [ms[i] for i in sorted(ahead)], sorted(ahead)
        place = {i: k for k, i in enumerate(back)}
        calls = forecast.Calls(forecast.Tape(sub, [(place[r[0]], *r[1:]) for r in rows if r[0] in ahead and r[1] <= at], model), at, model)
        for k, i in enumerate(back):
            c = float(calls.cents[k])
            if math.isnan(c) or close[i] is None or calls.quiet[k] > forecast.QUIET_MIN:
                continue
            moved = 100 * (close[i] - float(calls.mid[k]))
            slope.append((c, moved))
            if abs(c) >= 1:
                moves.setdefault(i, []).append((abs(c), moved if c > 0 else -moved))
        for w in forecast.wanted(calls, prm):
            i, side = whole.place[w["token_id"]]
            bid, ask, *_ = whole.trades.quotes(np.array([i]), np.array([at]))
            ours = float(bid[0]) if side == 0 else 1 - float(ask[0])
            got = forecast.fills(*whole.against(i, side, at + 120, at + HOUR), ours, 1e12, 50)
            for way in fills:
                if got[way] is not None and w["token_id"] not in fills[way]:
                    c = close[i] if side == 0 else 1 - close[i]
                    fills[way][w["token_id"]] = (100 * (c - ours), w["event_slug"])
    c, y = np.array(slope).T
    said = [(float(np.mean([a for a, _ in v])), ms[i]["ev"]) for i, v in moves.items()]
    emit("REPLAY", {"hours": (now - end) // HOUR, "calls": len(c), "corr": round(float(np.corrcoef(c, np.clip(y, -12, 12))[0, 1]), 3),
                    "a_cent_or_more_said": summed(said), "and_moved": summed([(float(np.mean([m for _, m in v])), ms[i]["ev"]) for i, v in moves.items()]),
                    "buys_first_in_line": summed(list(fills["touch"].values())), "buys_last_in_line": summed(list(fills["below"].values()))})


def coming(client) -> None:
    t0 = time.time()
    calls = forecast.Scan(client).get(300)
    if calls is None:
        raise SystemExit("the live forecast failed")
    want = forecast.wanted(calls, forecast.DEFAULTS)
    books = {str(b.get("asset_id")): b for b in client.books([t for m in calls.markets for t in m["tokens"][:1]] + [w["token_id"] for w in want])}
    gap = []
    for i, m in enumerate(calls.markets):
        bid, ask, _ = forecast.best(books.get(m["tokens"][0]) or {})
        if bid and ask and not math.isnan(calls.mid[i]) and ask - bid <= .1 and calls.quiet[i] <= forecast.QUIET_MIN:
            gap.append(abs(100 * ((bid + ask) / 2 - float(calls.mid[i]))))
    put, _ = forecast.orders(want, books, {}, {}, forecast.DEFAULTS, int(time.time()))
    emit("COMING", {"seconds": round(time.time() - t0, 1), "markets": len(calls.markets), "calls": int(np.isfinite(calls.cents).sum()),
                    "a_cent_or_more": int((np.abs(np.nan_to_num(calls.cents)) >= 1).sum()), "wanted": len(want), "buys": len(put),
                    "dollars": sum(w["stake"] for w in put), "fresh_midpoints_within_1c_of_the_book": round(float(np.mean(np.array(gap) <= 1)), 3) if gap else None,
                    "of": len(gap)})


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    store, client = Path("forecast-store"), PolymarketClient()
    store.mkdir(exist_ok=True)
    release = Release(forecast_store.TAG)
    end = forecast_store.download(release, store)[0]
    path, _ = forecast_learn.learn(store, now=end)
    replay(client, forecast.Model(path), max(end, LOOKED_AT), int(time.time()))
    if forecast_store.newest_model(release.assets()) is None:
        forecast_learn.main(["--store", str(store)])
    coming(client)


if __name__ == "__main__":
    main()
