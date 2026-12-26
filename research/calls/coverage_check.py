"""Why the forecast misses some of the sides Hasan's rules decide (research/job.txt "calls.coverage_check"; taken out again after it).

Reads the live database, never writes. It prints counts and time offsets only.
"""
from __future__ import annotations

import logging
import time
from collections import Counter, defaultdict

from sbmodel import catalogue, forecast_feed
from sbmodel import forecast_inputs as F
from sbmodel.client import GAME_SLUG, PolymarketClient

from ..common import connect_readonly, emit


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    client, at = PolymarketClient(), int(time.time())
    with connect_readonly() as conn:
        sides = conn.execute("""SELECT r.condition_id, r.verdict, r.sport, r.market_type, m.event_slug, extract(epoch FROM m.game_start)::bigint,
                                       extract(epoch FROM m.updated_at)::bigint
                                FROM rule_picks r JOIN markets m USING (condition_id)
                                WHERE r.game_start > now() - interval '3 hours' AND r.game_start < now() + interval '36 hours'""").fetchall()
        coming = conn.execute("""SELECT condition_id, sport, extract(epoch FROM game_start)::bigint FROM markets
                                 WHERE is_game AND NOT closed AND game_start > now() AND game_start < now() + interval '48 hours'""").fetchall()
    codes = catalogue.sport_codes(client)
    conds = sorted({s[0] for s in sides} | {c[0] for c in coming})
    raw = {}
    for i in range(0, len(conds), 40):
        for m in client.gamma_markets(conds[i:i + 40]):
            raw[m.get("conditionId")] = m
    covered = {m["cond"] for m in forecast_feed.markets(client, at, at + 48 * 3600)}
    why, facts = Counter(), []
    for cond, verdict, sport, kind, slug, start, updated in sides:
        if cond in covered:
            why[verdict, "covered"] += 1
            continue
        m = raw.get(cond)
        if m is None:
            why[verdict, "not on Gamma"] += 1
            continue
        p = catalogue.parse_market(m, codes)
        gs = int(p["game_start"].timestamp()) if p["game_start"] else None
        volume = float(m.get("volumeNum") or 0)
        reason = ("more markets" if (p["event_slug"] or "").endswith("-more-markets") else "bet type" if p["market_type"] not in F.TYPES else
                  "closed" if m.get("closed") else "no start" if gs is None else "started, by both clocks" if gs <= at and start <= at else
                  "started, by Polymarket's clock now" if gs <= at else "little bet" if volume < forecast_feed.MIN_VOLUME else
                  "slug" if not GAME_SLUG.search(p["event_slug"] or "") else "unexplained")
        why[verdict, reason] += 1
        if reason in ("unexplained", "started, by Polymarket's clock now", "slug", "no start", "closed"):
            end = catalogue.parse_ts(m.get("endDate"))
            facts.append({"why": reason, "verdict": verdict, "sport": sport, "type": kind, "start_moved_min": None if gs is None else (gs - start) // 60,
                          "start_in_min": None if gs is None else (gs - at) // 60, "end_in_h": None if end is None else round((end.timestamp() - at) / 3600),
                          "volume": round(volume), "fresh_h": round((at - updated) / 3600, 1), "active": m.get("active"), "accepting": m.get("acceptingOrders")})
    emit("WHY", {" / ".join(k): n for k, n in why.most_common()})
    for f in facts[:40]:
        emit("MISSED", f)
    # How far our stored start times are from Polymarket's now, for every coming game we hold.
    moved, n = defaultdict(list), Counter()
    for cond, sport, start in coming:
        m = raw.get(cond)
        p = catalogue.parse_market(m, codes) if m else None
        if p is None or p["game_start"] is None:
            n[sport, "unknown"] += 1
            continue
        d = (int(p["game_start"].timestamp()) - start) // 60
        n[sport, "same" if abs(d) < 5 else "earlier" if d < 0 else "later"] += 1
        if abs(d) >= 5:
            moved[sport].append(d)
    emit("STARTS", {" ".join(k): v for k, v in n.most_common(60)})
    emit("MOVED_MIN", {k: sorted(v)[:40] for k, v in moved.items()})


if __name__ == "__main__":
    main()
