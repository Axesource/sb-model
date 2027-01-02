"""Command line: python -m sbmodel <command> [<command> ...]   (run in the order listed below)

  init-db     create tables
  discover    find wallets (leaderboards + big settled games)
  sync        pull new trades for every tracked wallet
  picks       settle picks, fetch price histories, compute CLV
  score       write today's per-wallet scores
  wallets     a wallet run, about every 3 hours: all of the above in order, then the paper bets are graded and the open
              buys checked (filled, or off on injury news); it places no bets. With --if-stale it runs only if one is due
              (sbmodel/schedule.py), and is the nightly if that is
  nightly     the day's full wallet run: the schema first, and at the end wallets that add nothing leave, games past the
              retention go to the archive, the tables' space is given back, and Sheets gets a push if configured
  report      print the top of the source leaderboard
  validate    phase 0 test: our P&L vs Polymarket's on the same markets
  dbstats     table sizes and row counts
  inspect     one wallet's stored rows next to Polymarket's activity and positions (--wallet)
  apispec     the Data API's own list of parameters and fields for the endpoints we use
  sheetrows   print the Sources tab rows (what the Sheets push writes), one JSON list per line
  prune       drop what scoring never uses (props, markets nobody picked) and give the space back
  cleanup     remove bots, hedgers, settled neutral wallets and wallets with too little activity (the nightly
              does it too, up to a cap; see sbmodel/cleanup.py)
  export      every tracked wallet with its status and record, as CSV lines starting "CSV|"
  grade       grade the paper log: closing prices, CLV, results; a review every 100 graded picks
  auto        the nightly if it's due, otherwise pregame (see AUTO_NIGHTLY_HOURS); only the dispatcher asks for it
  pregame     a bet scan, the only run that places bets: sync the tails and fades, refresh and log the card, take each
              logged game's last sportsbook line, injuries and Sigorum view, and grade what has started
  probe       look at ESPN and Sigorum page layouts (no database)
  closecheck  sample tokens' price histories around the game start, to check closing prices (debugging)
  trim        give the tables' empty space back, deleting nothing (the nightly ends with it; sbmodel/prune.py)
  review      wallets sent by hand (--wallet, any number: 0x addresses, profile links or @names): track them for
              good, read and score them now, and print a verdict for each as a "REVIEW {...}" line; with
              --via tape, research tape candidates, which the cleanup may drop like any discovered wallet; with
              --via hold, quiet tape candidates, kept while they don't bet so they're read again when they do
  alerts      claim the new staked bets' alerts (claim_bet_alerts in alerts.sql: marks them sent) and print each as
              an "ALERT {...}" line, for when the scheduled task can't reach the database itself
  simbids     the paper bets taken at the ask (before Dec 14) replayed as resting buys at the bid, with no fee,
              counted only if the price came down to the bid before the start (read-only; sbmodel/simbids.py)
  rulecheck   the backtest of Hasan's rules on the paper log: every logged side decided as of when it was logged,
              at the bid then; cutoffs tuned on the oldest 70%, tested once on the newest 30% (read-only;
              sbmodel/rulecheck.py)
  rulerecord  how the rules' bets are doing and whether that is more than luck: filled beside never filled, the strict
              rule's bets beside the ones it would drop, errors by game, and the go-live test (read-only;
              sbmodel/rulerecord.py)
  forecast    try our own price forecast on the coming games: reads the newest model and the feeds, and says how many calls
              it makes and how long it takes (no database; sbmodel/forecast.py)
  forecastrecord  how the forecast's own paper bets are doing, and the rules' bets by what it said of them (read-only)
  newscheck   what the NBA's injury report says for the coming NBA sides that are bets or that a price drop stopped:
              any news since the bettor bought and, for a buy that hasn't filled, since it went in; and how past price
              drops did with news and without (read-only; sbmodel/nbanews.py)
  notifytest  send one test phone alert through ntfy, to check the NTFY_TOPIC secret (sbmodel/notify.py); every
              run that logs a staked bet pushes it the same way
  discordtest send one test message to the Discord channel, to check the DISCORD_WEBHOOK_URL secret
              (sbmodel/discord.py); every run that logs a bet sends it the same way. With
              --last, the latest bet and its status; with --record, the track record, to its own channel
              (DISCORD_RECORD_WEBHOOK_URL; sbmodel/discord_record.py)
  reflex      send the Reflex picks not sent yet to Discord, say which were taken back, grade the finished ones and post
              their results, with a record of their own (sbmodel/reflex.py); every bet scan and wallet run does it too.
              With --again, the open picks are sent once more
  fills       check the open resting buys against the prices since they went in: filled so far, or still resting
              (every wallet run and bet scan does it too; check_open_fills in sbmodel/grading.py)
"""
from __future__ import annotations

import argparse
import json
import logging
import time
from datetime import datetime, timezone

import psycopg

from . import catalogue, config, db, discover, picks, schedule, scoring, sheets, sync, validate  # noqa: F401
from .client import PolymarketClient

log = logging.getLogger("sbmodel")


AUTO_NIGHTLY_HOURS = (8, 22)  # UTC hours when an auto run may start the nightly
WALLET_RUNS = {"wallets", "nightly"}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="sbmodel")
    ap.add_argument("commands", nargs="+", choices=["init-db", "discover", "sync", "picks", "score", "wallets", "nightly", "report",
                                        "validate", "dbstats", "inspect", "apispec", "sheetrows", "prune", "dash",
                                        "cleanup", "export", "probe", "grade", "pregame", "auto", "review", "trim",
                                        "closecheck", "alerts", "simbids", "notifytest", "fills", "rulecheck",
                                        "rulerecord", "newscheck", "discordtest", "forecast", "forecastrecord", "reflex"])
    ap.add_argument("--limit", type=int, default=None, help="max wallets / tokens this run")
    ap.add_argument("--skip-discover", action="store_true")
    ap.add_argument("--no-compact", action="store_true",
                    help="prune and cleanup: free deleted rows' space for reuse instead of rewriting the tables")
    ap.add_argument("--weak", action="store_true",
                    help="cleanup: take out the neutral wallets that lose to the close over 50+ bets, and no other "
                         "wallets (the nightly never does)")
    ap.add_argument("--extras", action="store_true",
                    help="cleanup: clear old daily scores and watcher trades nothing reads; no wallets, unless with "
                         "--weak (the nightly never does)")
    ap.add_argument("--if-stale", action="store_true",
                    help="wallets only if a wallet run is due: the last one started long enough ago and no bet scan is "
                         "near (sbmodel/schedule.py)")
    ap.add_argument("--wallet", action="append", default=[],
                    help="wallet(s) for inspect or review, the only ones to sync, or the only ones cleanup removes")
    ap.add_argument("--via", default="manual", choices=["manual", "tape", "hold"],
                    help="review: manual (sent by hand: kept whatever its record), tape (a research tape "
                         "candidate: the cleanup treats it like any discovered wallet) or hold (a quiet tape "
                         "candidate: kept while it doesn't bet, so it's read again when it does)")
    ap.add_argument("--last", action="store_true", help="discordtest: send the latest bet again, with its status")
    ap.add_argument("--record", action="store_true", help="discordtest: send the track record to its own channel")
    ap.add_argument("--again", action="store_true", help="reflex: send the open picks again, in the look they have now")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if set(args.commands) == {"probe"}:  # outside sources only; no database
        from .probe import run
        run()
        return
    if set(args.commands) == {"forecast"}:
        from .forecast import Scan
        if Scan(PolymarketClient()).get(600) is None:
            raise SystemExit("the forecast failed")
        return
    if set(args.commands) == {"discordtest"}:
        from .discord import send_last, send_test
        from .discord_record import send_now
        log.info("Discord: %s", send_now(db.connect()) if args.record else
                 send_last(db.connect()) if args.last else send_test())
        return
    conn = db.connect()
    client = PolymarketClient()
    started = time.time()
    deadline = started + config.RUN_BUDGET_MINUTES * 60
    cmds = set(args.commands)
    if "auto" in cmds:
        # GitHub's schedule fires each slot hours late (13 to 19 hours on Dec 11-12), so a scheduled run works out
        # what's due when it starts instead of trusting which slot fired: the nightly if none finished in 20 hours
        # and US games have settled (8:00 to 22:00 UTC), or in 30 hours at any hour; otherwise a pre-game run.
        due = db.nightly_due(conn, time.gmtime().tm_hour, AUTO_NIGHTLY_HOURS)
        cmds = (cmds - {"auto"}) | ({"nightly"} if due else {"pregame"})
        log.info("auto: %s", "nightly" if due else "pre-game run")
    now = datetime.now(timezone.utc)
    scan = schedule.next_scan(now)
    sync_until, prices_until = deadline, deadline + 1800
    if cmds & WALLET_RUNS:
        # A long one stops reading before the next bet scan, which would have to wait for it; the next one reads the rest.
        sync_until = min(sync_until, (scan - schedule.STOP_SYNC).timestamp())
        prices_until = min(prices_until, (scan - schedule.STOP_PRICES).timestamp())
    if args.if_stale and "wallets" in cmds:
        last, last_nightly = db.last_start(conn, WALLET_RUNS), db.last_start(conn, {"nightly"})
        due = schedule.wallets_due(last, last_nightly, now)
        log.info("wallet run: %s (the last one started %s, the next bet scan is at %s)", due or "none due",
                 last and last.astimezone(schedule.TORONTO).strftime("%b %d, %H:%M"), scan.strftime("%H:%M"))
        if due is None:
            return
        cmds = (cmds - {"wallets"}) | {due}

    if cmds & {"init-db", "nightly"}:
        try:
            db.init_schema(conn)
        except psycopg.OperationalError:
            if "init-db" in cmds:
                raise
            # The schema from the last run is still in place; a nightly that skips it beats no nightly.
            conn.rollback()
            log.exception("schema not applied this run; going on with the one in place")
        from .dashboard import refresh
        log.info("dashboard snapshot: %s", refresh(conn, client))  # the schema starts it empty
    if "prune" in cmds:
        from .prune import compact, prune, vacuum
        log.info("pruned: %s", prune(conn))
        log.info("database afterwards: %.0f MB", vacuum(conn) if args.no_compact else compact(conn))
    if "trim" in cmds:
        from .prune import trim
        log.info("space given back: %s", trim(conn, deadline=deadline))
    if "export" in cmds:
        from .export import print_csv
        log.info("exported %d wallets", print_csv(conn))
    if "cleanup" in cmds:
        from .cleanup import clear_extras, remove_wallets
        if args.wallet and (args.weak or args.extras):
            raise SystemExit("cleanup: --wallet goes without --weak or --extras")
        if args.extras:
            log.info("old helper rows cleared: %s", clear_extras(conn))
        if args.weak or not args.extras:
            log.info("removed: %s", remove_wallets(conn, compact=not args.no_compact, weak=args.weak,
                                                       only=args.wallet or None))
    if "discover" in cmds or (cmds & WALLET_RUNS and not args.skip_discover):
        log.info("wallet lists: %s", discover.from_lists(conn))
        log.info("leaderboards: %d rows", discover.from_leaderboards(conn, client))
        log.info("big games: %d wallets", discover.from_big_games(conn, client))
        try:  # wallets sent by hand may be off the top 1,000 the board read covers
            from .review import refresh_lifetime
            log.info("hand-picked wallets' lifetime records: %d", refresh_lifetime(conn, client))
        except Exception:
            conn.rollback()
            log.exception("hand-picked wallets' lifetime records not refreshed this run")
    if cmds & {"sync", *WALLET_RUNS}:
        only = [w.lower() for w in args.wallet] or None  # --wallet: read just these wallets
        log.info("sync: %s", sync.sync_all(conn, client, limit=args.limit, deadline=sync_until, only=only))
    if cmds & {"picks", *WALLET_RUNS}:
        log.info("refreshed %d unsettled markets", catalogue.refresh_unsettled(conn, client))
        log.info("picks settled: %d", picks.settle_picks(conn))
        log.info("price histories: %d", picks.fetch_prices(conn, client, limit=args.limit, deadline=prices_until))
    if cmds & {"score", *WALLET_RUNS}:
        log.info("roles: %s", scoring.score_all(conn))
    if "nightly" in cmds:
        # Wallets that add nothing leave each night, archived first, so new ones have room: bots and hedgers,
        # settled neutral wallets, and quiet ones off the profit boards (sbmodel/cleanup.py). A night that would
        # take more than NIGHTLY_MAX_SHARE of them leaves it for a manual cleanup run.
        from .cleanup import NIGHTLY_MAX_SHARE, remove_wallets
        try:
            log.info("wallets removed: %s", remove_wallets(conn, max_share=NIGHTLY_MAX_SHARE, tidy=False))
        except Exception:  # the archive upload failed, so nothing was deleted; tomorrow's run tries again
            conn.rollback()
            log.exception("wallet cleanup skipped this run")
    sources = forecast = None
    if cmds & {"score", "pregame", "grade", *WALLET_RUNS}:
        from .grading import Sources
        sources = Sources()
    if "pregame" in cmds:
        # The tails' and fades' latest bets, so the card is fresh before the evening's games.
        roles = [r["wallet"] for r in conn.execute(
            """SELECT wallet FROM scores WHERE day = (SELECT max(day) FROM scores)
               AND role IN ('tail', 'light_tail', 'fade')""")]
        conn.commit()
        log.info("pre-game sync of %d tails and fades: %s", len(roles),
                 sync.sync_all(conn, client, deadline=time.time() + 25 * 60, only=roles))
        try:  # our own price forecast, worked out beside what comes next (sbmodel/forecast.py)
            from .forecast import Scan
            forecast = Scan(client)
        except Exception:
            log.exception("no forecast this scan")
    if cmds & {"pregame", *WALLET_RUNS}:
        try:  # nobody bets a game in play because we have a later start for it
            log.info("games begun before the start we had: %d markets", catalogue.refresh_started(conn, client))
        except Exception:
            conn.rollback()
            log.exception("early starts not read this run")
    if "review" in cmds:
        from .review import print_verdicts, review
        print_verdicts(review(conn, client, args.wallet, deadline=time.time() + 40 * 60, via=args.via))
    if cmds & {"sync", "picks", "score", "dash", "cleanup", "pregame", "review", *WALLET_RUNS}:
        from .dashboard import refresh
        # Only a bet scan logs what it finds: the rules' bets, and every side the card shows with an edge.
        log.info("dashboard snapshot: %s", refresh(conn, client, log_signals="pregame" in cmds, sources=sources, forecast=forecast))
    if cmds & WALLET_RUNS and "pregame" not in cmds:
        # The bets already in: has an open buy filled, or is it off because of injury news? A scan does this itself. One
        # that is off goes to Discord now, not with the next scan, which can be hours away at night.
        from . import discord, rules
        try:
            log.info("open buys: %s", rules.check_open(conn, client, rules.Reports()))
        except Exception:
            conn.rollback()
            log.exception("open buys not checked this run")
        log.info("Discord: %s", discord.send_new_bets(conn))
    if cmds & {"pregame", *WALLET_RUNS}:
        from .grading import snapshot
        log.info("pre-game facts taken for %d logged sides", snapshot(conn, sources))
    if cmds & {"pregame", "grade", *WALLET_RUNS}:
        from .grading import grade, grade_shadow
        log.info("grading: %s", grade(conn, client, sources))
        try:
            log.info("shadow log graded: %s", grade_shadow(conn, client))
        except Exception:
            conn.rollback()
            log.exception("shadow log not graded this run")
        from . import rules
        try:  # Hasan's rules keep their own record (sbmodel/rules.py)
            log.info("rules graded: %s", rules.grade(conn, client))
        except Exception:
            conn.rollback()
            log.exception("rules' record not graded this run")
        from .discord_record import send_record
        log.info("Discord record: %s", send_record(conn))  # what has settled, to Hasan's record channel
        try:  # the forecast's own paper bets (sbmodel/forecast.py)
            from .forecast import grade as grade_forecast
            log.info("forecast's bets graded: %s", grade_forecast(conn, client))
        except Exception:
            conn.rollback()
            log.exception("forecast's bets not graded this run")
    if cmds & {"pregame", "reflex", *WALLET_RUNS}:
        from .reflex import run as run_reflex
        log.info("Reflex picks: %s", run_reflex(conn, again=args.again and "reflex" in cmds))  # apart from the rules' bets and their record
    if cmds & {"pregame", "fills", *WALLET_RUNS}:
        from .grading import check_open_fills
        try:
            log.info("open resting buys: %s", check_open_fills(conn, client))
        except Exception:
            conn.rollback()
            log.exception("open resting buys not checked this run")
    if "nightly" in cmds:
        sheets.push(conn)
        size = conn.execute("SELECT pg_database_size(current_database()) AS b").fetchone()["b"]
        counts = conn.execute(
            """SELECT (SELECT count(*) FROM sources) AS wallets, (SELECT count(*) FROM picks) AS pick_rows,
                      (SELECT count(*) FROM markets) AS markets""").fetchone()
        log.info("database: %.0f MB, %s", size / 1e6, dict(counts))
        from .prune import expire
        if config.RETAIN_DAYS > 0:
            try:
                log.info("games over %d days old removed: %s", config.RETAIN_DAYS, expire(conn, config.RETAIN_DAYS))
            except Exception:  # the archive upload failed, so nothing was deleted; tomorrow's run tries again
                log.exception("retention skipped this run")
    if cmds & WALLET_RUNS:
        # The run rewrote many rows; free the old versions for reuse now, while nothing holds them (autovacuum during
        # the run can't), so the next run's rows fill that space instead of growing the database.
        from .prune import vacuum
        vacuum(conn)
    if "nightly" in cmds:
        # Then give the holes the night's deletions left back, and rebuild bloated indexes, so the files (what the
        # plan's 500 MB counts, and what sync's hold-back reads) stay the size of the data. Deletes nothing.
        from .prune import trim
        try:
            log.info("space given back: %s", trim(conn, deadline=time.time() + 30 * 60))
        except Exception:
            conn.rollback()
            log.exception("space not given back this run")
    if "notifytest" in cmds:
        from .notify import send_test
        log.info("phone alerts: %s", send_test())
    if "alerts" in cmds:
        rows = conn.execute("SELECT * FROM claim_bet_alerts()").fetchall()
        conn.commit()
        for r in rows:
            print("ALERT " + json.dumps(dict(r), default=str))
        log.info("bet alerts claimed: %d", len(rows))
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
        from .dbstats import dbstats
        dbstats(conn)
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
    if "closecheck" in cmds:
        from .closecheck import closecheck
        closecheck(conn, client)
    if "simbids" in cmds:
        from .simbids import print_simulation, simulate
        print_simulation(*simulate(conn, client))
    if "rulecheck" in cmds:
        from .rulecheck import backtest, print_backtest
        print_backtest(backtest(conn))
    if "rulerecord" in cmds:
        from .rulerecord import print_record
        print_record(conn)
    if "forecastrecord" in cmds:
        from .forecast import print_record as print_forecast_record
        print_forecast_record(conn)
    if "newscheck" in cmds:
        from .nbanews import newscheck
        newscheck(conn, client)
    if "validate" in cmds:
        res = validate.validate(conn, client)
        for r in res:
            print(json.dumps(r))
        passed = sum(r["pass"] for r in res)
        print(f"{passed}/{len(res)} wallets within 2%")
    for command in ("nightly", "wallets", "pregame"):
        if command in cmds:
            db.record_run(conn, command, started)
    log.info("API calls: %d", client.calls)


if __name__ == "__main__":
    main()
