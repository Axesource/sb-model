"""Command line: python -m sbmodel <command>

  init-db     create tables
  discover    find wallets (leaderboards + big settled games)
  sync        pull new trades for every tracked wallet
  picks       settle picks, fetch price histories, compute CLV
  score       write today's per-wallet scores
  nightly     all of the above in order, then push to Sheets if configured
  report      print the top of the source leaderboard
  validate    phase 0 test: our P&L vs Polymarket's on the same markets
  dbstats     table sizes and row counts
"""
from __future__ import annotations

import argparse
import json
import logging
import time

from . import catalogue, config, db, discover, picks, scoring, sheets, sync, validate
from .client import PolymarketClient

log = logging.getLogger("sbmodel")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="sbmodel")
    ap.add_argument("command", choices=["init-db", "discover", "sync", "picks", "score", "nightly", "report",
                                        "validate", "dbstats"])
    ap.add_argument("--limit", type=int, default=None, help="max wallets / tokens this run")
    ap.add_argument("--skip-discover", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    conn = db.connect()
    client = PolymarketClient()
    deadline = time.time() + config.RUN_BUDGET_MINUTES * 60
    cmd = args.command

    if cmd in ("init-db", "nightly"):
        db.init_schema(conn)
    if cmd == "discover" or (cmd == "nightly" and not args.skip_discover):
        log.info("leaderboards: %d rows", discover.from_leaderboards(conn, client))
        log.info("big games: %d wallets", discover.from_big_games(conn, client))
    if cmd in ("sync", "nightly"):
        log.info("sync: %s", sync.sync_all(conn, client, limit=args.limit, deadline=deadline))
    if cmd in ("picks", "nightly"):
        log.info("refreshed %d unsettled markets", catalogue.refresh_unsettled(conn, client))
        log.info("picks settled: %d", picks.settle_picks(conn))
        log.info("price histories: %d", picks.fetch_prices(conn, client, limit=args.limit, deadline=deadline + 1800))
    if cmd in ("score", "nightly"):
        log.info("roles: %s", scoring.score_all(conn))
    if cmd == "nightly":
        sheets.push(conn)
        size = conn.execute("SELECT pg_database_size(current_database()) AS b").fetchone()["b"]
        counts = conn.execute(
            """SELECT (SELECT count(*) FROM sources) AS wallets, (SELECT count(*) FROM picks) AS pick_rows,
                      (SELECT count(*) FROM markets) AS markets""").fetchone()
        log.info("database: %.0f MB, %s", size / 1e6, dict(counts))
    if cmd in ("report", "nightly"):
        for r in scoring.leaderboard(conn, 25):
            print(json.dumps({k: (float(v) if hasattr(v, "is_finite") else v) for k, v in r.items()}, default=str))
    if cmd == "dbstats":
        for r in conn.execute(
                """SELECT relname, pg_total_relation_size(relid) / 1e6 AS mb, n_live_tup, n_dead_tup
                   FROM pg_stat_user_tables ORDER BY 2 DESC"""):
            print(dict(r))
        print(dict(conn.execute("SELECT pg_database_size(current_database()) / 1e6 AS db_mb").fetchone()))
        print(dict(conn.execute(
            """SELECT count(*) AS rows,
                      count(*) FILTER (WHERE s.sync_capped) AS rows_capped_wallets,
                      count(*) FILTER (WHERE p.buy_usdc < 5) AS rows_under_5,
                      count(DISTINCT p.wallet) AS wallets,
                      count(DISTINCT p.wallet) FILTER (WHERE s.sync_capped) AS capped_wallets
               FROM picks p JOIN sources s USING (wallet)""").fetchone()))
        print(dict(conn.execute(
            """WITH w AS (SELECT wallet, count(*) FILTER (WHERE buy_usdc >= 5) AS n FROM picks GROUP BY wallet)
               SELECT count(*) FILTER (WHERE n >= 50) AS wallets_50plus, sum(n) FILTER (WHERE n >= 50) AS rows_50plus,
                      count(*) FILTER (WHERE n < 50) AS wallets_under_50, sum(n) FILTER (WHERE n < 50) AS rows_under_50
               FROM w""").fetchone()))
    if cmd == "validate":
        res = validate.validate(conn, client)
        for r in res:
            print(json.dumps(r))
        passed = sum(r["pass"] for r in res)
        print(f"{passed}/{len(res)} wallets within 2%")
    log.info("API calls: %d", client.calls)


if __name__ == "__main__":
    main()
