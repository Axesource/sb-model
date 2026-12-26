"""The forecast's whole path on the real feeds before it goes live, with the live database only read (research/job.txt "calls.dry_run").

A. The sides Hasan's rules have decided for the coming games: does the forecast cover them, and what would it say of them?
B. Its own paper bets in a throwaway database on the runner: seven scans, 5 minutes apart, then the grading of the games that
   have started. The 3 hours before the start are taken off, so that there are some.

It prints counts only.
"""
from __future__ import annotations

import logging
import subprocess
import time
from collections import Counter

from sbmodel import db, forecast
from sbmodel.client import PolymarketClient

from ..common import connect_readonly, emit

LOCAL = "postgresql://postgres:dry@localhost:5432/postgres"


def coverage(calls: forecast.Calls) -> None:
    with connect_readonly() as conn:
        sides = conn.execute("""SELECT token_id, verdict, sport, market_type FROM rule_picks
                                WHERE game_start > now() + interval '10 minutes' AND game_start < now() + interval '36 hours'""").fetchall()
    said, missing = Counter(), Counter()
    for token, verdict, sport, kind in sides:
        call = calls.side(token)
        code, why = forecast.check(call, {"rule_forecast_quiet": 50, "rule_forecast_min": 0})
        said[verdict, "for" if code is None else code if code == "call" else why.split(":")[0].split(" the game")[0] + (
            "" if call is None else " (little bet)" if call["cents"] is None and call["volume"] < forecast.MIN_VOLUME else
            " (no price)" if call["cents"] is None else " (quiet)")] += 1
        if call is None:
            missing[f"{sport} {kind}"] += 1
    emit("COVERAGE", {"sides": len(sides), "said": {" / ".join(k): n for k, n in said.most_common()}, "not_covered": dict(missing.most_common(20))})


def paper_bets(client: PolymarketClient, calls: forecast.Calls) -> None:
    for c in (["systemctl", "start", "postgresql.service"], ["-u", "postgres", "psql", "-c", "ALTER USER postgres PASSWORD 'dry'"]):
        subprocess.run(["sudo", *c], check=True)
    conn = db.connect(LOCAL)
    db.init_schema(conn)
    conn.execute("INSERT INTO model_params (key, value) VALUES ('forecast_min_hours', 0) ON CONFLICT (key) DO UPDATE SET value = 0")
    conn.commit()
    for k in range(7):
        if k:
            time.sleep(300)
            calls = forecast.Scan(client).get(300)
        t0 = time.time()
        emit("PAPER", {"scan": k + 1, **forecast.paper(conn, client, calls), "seconds": round(time.time() - t0, 1)})
    time.sleep(360)
    emit("GRADED", forecast.grade(conn, client))
    emit("ROWS", dict(conn.execute("""SELECT count(*) bets, count(DISTINCT event_slug) games, count(*) FILTER (WHERE order_at IS NOT NULL) standing,
        count(touch_at) touch, count(queue_at) queue, count(below_at) below, count(close_price) closed, count(payout) settled,
        count(*) FILTER (WHERE touch_at < first_at) filled_before_it_went_in, count(*) FILTER (WHERE below_at IS NOT NULL AND touch_at IS NULL) below_without_touch,
        count(*) FILTER (WHERE queue_at < touch_at OR below_at < queue_at) out_of_order, max(scans) most_scans FROM forecast_bets""").fetchone()))
    emit("MOST_ON_A_GAME", conn.execute("""SELECT max(s) FROM (SELECT sum(CASE WHEN order_at IS NOT NULL THEN greatest(order_stake, touch_stake)
        ELSE touch_stake END) s FROM forecast_bets GROUP BY event_slug) x""").fetchone())
    forecast.print_record(conn)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    client = PolymarketClient()
    calls = forecast.Scan(client).get(300)
    coverage(calls)
    paper_bets(client, calls)


if __name__ == "__main__":
    main()
