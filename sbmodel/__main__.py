"""Command line: python -m sbmodel <command> [<command> ...]   (run in the order listed below)

  init-db     create tables
  discover    find wallets (leaderboards + big settled games)
  sync        pull new trades for every tracked wallet
  picks       settle picks, fetch price histories, compute CLV
  score       write today's per-wallet scores
  nightly     all of the above in order, then push to Sheets if configured
  report      print the top of the source leaderboard
  validate    phase 0 test: our P&L vs Polymarket's on the same markets
  dbstats     table sizes and row counts
  inspect     one wallet's stored rows next to Polymarket's activity and positions (--wallet)
  apispec     the Data API's own list of parameters and fields for the endpoints we use
  sheetrows   print the Sources tab rows (what the Sheets push writes), one JSON list per line
  prune       drop what scoring never uses (props, markets nobody picked) and give the space back
"""
from __future__ import annotations

import argparse
import json
import logging
import time

from . import catalogue, config, db, discover, picks, scoring, sheets, sync, validate  # noqa: F401
from .client import PolymarketClient

log = logging.getLogger("sbmodel")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="sbmodel")
    ap.add_argument("commands", nargs="+", choices=["init-db", "discover", "sync", "picks", "score", "nightly", "report",
                                        "validate", "dbstats", "inspect", "apispec", "sheetrows", "prune"])
    ap.add_argument("--limit", type=int, default=None, help="max wallets / tokens this run")
    ap.add_argument("--skip-discover", action="store_true")
    ap.add_argument("--wallet", action="append", default=[], help="wallet(s) for inspect")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    conn = db.connect()
    client = PolymarketClient()
    deadline = time.time() + config.RUN_BUDGET_MINUTES * 60
    cmds = set(args.commands)

    if cmds & {"init-db", "nightly"}:
        db.init_schema(conn)
    if "prune" in cmds:
        from .prune import compact, prune
        log.info("pruned: %s", prune(conn))
        log.info("database after compacting: %.0f MB", compact(conn))
    if "discover" in cmds or ("nightly" in cmds and not args.skip_discover):
        log.info("leaderboards: %d rows", discover.from_leaderboards(conn, client))
        log.info("big games: %d wallets", discover.from_big_games(conn, client))
    if cmds & {"sync", "nightly"}:
        log.info("sync: %s", sync.sync_all(conn, client, limit=args.limit, deadline=deadline))
    if cmds & {"picks", "nightly"}:
        log.info("refreshed %d unsettled markets", catalogue.refresh_unsettled(conn, client))
        log.info("picks settled: %d", picks.settle_picks(conn))
        log.info("price histories: %d", picks.fetch_prices(conn, client, limit=args.limit, deadline=deadline + 1800))
    if cmds & {"score", "nightly"}:
        log.info("roles: %s", scoring.score_all(conn))
    if "nightly" in cmds:
        sheets.push(conn)
        size = conn.execute("SELECT pg_database_size(current_database()) AS b").fetchone()["b"]
        counts = conn.execute(
            """SELECT (SELECT count(*) FROM sources) AS wallets, (SELECT count(*) FROM picks) AS pick_rows,
                      (SELECT count(*) FROM markets) AS markets""").fetchone()
        log.info("database: %.0f MB, %s", size / 1e6, dict(counts))
    if cmds & {"report", "nightly"}:
        conv = lambda v: float(v) if hasattr(v, "is_finite") else v  # noqa: E731
        for key, val in scoring.summary(conn).items():
            if isinstance(val, list):
                print(f"== {key}")
                for r in val:
                    print(json.dumps({k: conv(v) for k, v in r.items()}, default=str))
            else:
                print(f"== {key}: " + json.dumps({k: conv(v) for k, v in val.items()}, default=str))
    if "dbstats" in cmds:
        for r in conn.execute(
                """SELECT relname, pg_total_relation_size(relid) / 1e6 AS mb, n_live_tup, n_dead_tup
                   FROM pg_stat_user_tables ORDER BY 2 DESC"""):
            print(dict(r))
        print(dict(conn.execute("SELECT pg_database_size(current_database()) / 1e6 AS db_mb").fetchone()))
        print(dict(conn.execute("SELECT count(*) AS rows, count(DISTINCT wallet_id) AS wallets FROM picks").fetchone()))
        print(dict(conn.execute("SELECT count(*) FILTER (WHERE active) AS active_wallets, "
                                "count(*) FILTER (WHERE sync_capped) AS capped, "
                                "count(*) FILTER (WHERE heavy) AS heavy, "
                                "count(*) FILTER (WHERE heavy AND last_synced_ts > 0) AS heavy_synced "
                                "FROM sources").fetchone()))
        # Game markets whose event slug doesn't end in a date (a cheap way to spot games in a trade feed).
        pattern = r"-\d{4}-\d{2}-\d{2}(-|$)"
        print(dict(conn.execute(
            """SELECT count(*) AS games, count(*) FILTER (WHERE event_slug !~ %s) AS no_date_slug,
                      (SELECT count(*) FROM picks p JOIN tokens t ON t.id = p.token
                       JOIN markets m2 ON m2.condition_id = t.condition_id
                       WHERE m2.event_slug !~ %s) AS picks_no_date_slug
               FROM markets WHERE is_game""", (pattern, pattern)).fetchone()))
        for r in conn.execute(
                """SELECT event_slug, market_type, sport, count(*) AS n FROM markets
                   WHERE is_game AND event_slug !~ %s GROUP BY 1, 2, 3 ORDER BY n DESC LIMIT 10""", (pattern,)):
            print("NODATE", dict(r))
        # Where the space goes: sides and totals (scored) vs everything else, and rows no pick uses.
        main = list(config.MAIN_LINES)
        print("SPLIT", dict(conn.execute(
            """SELECT count(*) FILTER (WHERE market_type = ANY(%s)) AS main_markets,
                      count(*) FILTER (WHERE NOT coalesce(market_type = ANY(%s), false)) AS other_markets
               FROM markets""", (main, main)).fetchone()))
        print("SPLIT", dict(conn.execute(
            """SELECT count(*) FILTER (WHERE m.market_type = ANY(%s)) AS main_tokens,
                      count(*) FILTER (WHERE NOT coalesce(m.market_type = ANY(%s), false)) AS other_tokens,
                      count(*) FILTER (WHERE NOT EXISTS (SELECT 1 FROM picks p WHERE p.token = t.id))
                          AS tokens_without_picks
               FROM tokens t JOIN markets m ON m.condition_id = t.condition_id""", (main, main)).fetchone()))
        print("SPLIT", dict(conn.execute(
            """SELECT count(*) FILTER (WHERE m.market_type = ANY(%s)) AS main_picks,
                      count(*) FILTER (WHERE NOT coalesce(m.market_type = ANY(%s), false)) AS other_picks
               FROM picks p JOIN tokens t ON t.id = p.token JOIN markets m ON m.condition_id = t.condition_id""",
            (main, main)).fetchone()))
        print("SPLIT", dict(conn.execute(
            """SELECT count(*) AS markets_without_picks FROM markets m
               WHERE NOT EXISTS (SELECT 1 FROM tokens t JOIN picks p ON p.token = t.id
                                 WHERE t.condition_id = m.condition_id)""").fetchone()))
    if "inspect" in cmds:
        from .inspect_wallet import inspect
        for w in args.wallet:
            inspect(conn, client, w)
    if "sheetrows" in cmds:
        for row in sheets.rows(conn, args.limit or 500):
            print("ROW " + json.dumps(row, default=str))
    if "apispec" in cmds:
        from .apispec import apispec
        apispec(client)
    if "validate" in cmds:
        res = validate.validate(conn, client)
        for r in res:
            print(json.dumps(r))
        passed = sum(r["pass"] for r in res)
        print(f"{passed}/{len(res)} wallets within 2%")
    log.info("API calls: %d", client.calls)


if __name__ == "__main__":
    main()
