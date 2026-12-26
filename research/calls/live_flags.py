"""Does Polymarket say that a game is being played while its start is still ahead? (research/job.txt "calls.live_flags"; taken out again after it)

Reads the live database, never writes. It prints counts and time offsets only.
"""
from __future__ import annotations

import logging
import time
from collections import Counter

from sbmodel import catalogue
from sbmodel.client import PolymarketClient

from ..common import connect_readonly, emit

FLAGS = ("live", "ended", "score", "elapsed", "period", "gameStatus", "finishedTimestamp", "startTime", "eventStartTime", "gameId", "eventDate")


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    client, at = PolymarketClient(), time.time()
    with connect_readonly() as conn:
        rows = conn.execute("""SELECT DISTINCT ON (event_slug) condition_id, sport, extract(epoch FROM game_start)::bigint FROM markets
                               WHERE is_game AND market_type = 'moneyline' AND event_slug ~ '-[0-9]{4}-[0-9]{2}-[0-9]{2}$'
                                 AND game_start BETWEEN now() - interval '3 days' AND now() + interval '18 hours' ORDER BY event_slug, condition_id""").fetchall()
    raw = {}
    conds = [r[0] for r in rows]
    for i in range(0, len(conds), 40):
        for m in client.gamma_markets(conds[i:i + 40]):
            raw[m.get("conditionId")] = m
    seen, present, state, early = Counter(), Counter(), Counter(), []
    for cond, sport, ours in rows:
        m = raw.get(cond)
        ev = ((m or {}).get("events") or [{}])[0]
        if not m:
            continue
        gs = catalogue.parse_market(m, set())["game_start"]
        gs = gs.timestamp() if gs else ours
        when = "ahead" if gs > at else "begun under 6h ago" if gs > at - 6 * 3600 else "older"
        seen[when] += 1
        for k in FLAGS:
            if ev.get(k) not in (None, "", 0):
                present[when, k] += 1
        state[when, f"live {ev.get('live')}", f"ended {ev.get('ended')}"] += 1
        done = catalogue.parse_ts(ev.get("finishedTimestamp"))
        if done is not None:
            early.append((sport, round((done.timestamp() - gs) / 60)))
        if when == "ahead" and (ev.get("live") or ev.get("ended")):
            emit("AHEAD_BUT_ON", {"sport": sport, "start_in_min": round((gs - at) / 60), "live": ev.get("live"), "ended": ev.get("ended"), "ours_in_min": round((ours - at) / 60)})
    emit("GAMES", seen)
    emit("PRESENT", {" / ".join(k): n for k, n in sorted(present.items())})
    emit("STATE", {" / ".join(k): n for k, n in state.most_common(20)})
    by = {}
    for s, x in early:
        by.setdefault(s, []).append(x)
    emit("FINISHED_MIN_AFTER_START", {s: sorted(v)[:60] for s, v in by.items() if len(v) >= 3})
    if raw:
        any_ = next(iter(raw.values()))
        emit("EVENT_KEYS", sorted(((any_.get("events") or [{}])[0]).keys()))
        emit("MARKET_KEYS", [k for k in sorted(any_.keys()) if "tart" in k or "ame" in k or "live" in k.lower()])


if __name__ == "__main__":
    main()
