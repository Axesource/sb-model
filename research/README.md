# Walk-forward backtest of the wallet model

Read-only research behind the live model's settings (Dec 2026). Nothing here writes to the database.

## How it works

- `extract.py` dumps the picks, tokens, markets, wallets and the latest scores (read-only session), and
  `prices.py` backfills every started market's price history from Polymarket (5-minute buckets where Polymarket
  still keeps them, about 60 days, hourly before that), in 6 shards. Both run in GitHub Actions
  (`.github/workflows/backtest.yml`, by hand, on a branch) because Polymarket isn't reachable from every
  machine; the outputs land in `research/data/` (not kept on main: about 50 MB).
- `wf.py` re-runs the live scoring (`sbmodel/scoring.py`) as of each nightly run, 10:00 UTC every day from 12 Sep
  to 10 Dec 2026, from the bets settled before it. With the database's own CLV and the live lifetime numbers it
  reproduces the live `scores` table exactly.
- `card.py` re-runs the card (`dash.best_bets`) at each run: positions held before the run in games 30 minutes to
  36 hours out, bought at the run's mid plus an assumed half spread (1¢; 2¢ college basketball; 3¢ esports maps
  and both-teams-to-score) plus the taker fee; settled against the result and the last price before the start.

## The studies

| Module | Question | Result file |
| --- | --- | --- |
| `report1.py` | Ask 1: the confidence-50 card over 90 days, by band and sport; days 1–60 vs 61–90 persistence | `results/ask1.json` |
| `signal.py` | Is there a copyable signal on every side the card scored, not only the picks? | `results/signal.json` |
| `persistence_blend.py` | Ask 1, wallet level: the CLV/results weight that best predicts next-30-day CLV | `results/persistence_blend.json` |
| `clv_weight_check.py` | The signal check at CLV weights 0.6, 0.9 and 1.0 (unpaired) | `results/clv_weight_check.json` |
| `paired.py` | Each model change against the one before it, on the same games, over all 90 days | `results/paired_checks.json` |
| `pricecheck.py` | Ask 3: the price check's push size and margin, and the calibration table | `results/ask3.json` |
| `ask4.py` | Ask 4: five rating changes, one at a time | `results/ask4_paired.json` |
| `ask5.py` | Is the push too big? The push re-fit walk-forward to the close and to the bets' CLV, the bet-rule table at each, and the Kelly sizing each supports | `results/ask5.json` |
| `ask6.py` | What to add or remove to turn the live rule's replay ROI positive: segments, 15 remove rules fixed in advance, a sport cut judged out of sample, other margins, push 0.5, a fade veto, the bets at the bid, and re-walked wallet variants (light tails, conviction, best 10/15/20/30 tails) | `results/ask6.json` |

| `book_check.py` | NFL moneylines: Polymarket's close against the books' no-vig closing line (nflverse), and the card's bets' CLV against each | `results/book_check.json` |
| `oddsportal.py` | Sportsbook odds (OddsPortal, through OddsHarvester) as the fair price on the paper log: do sides under it do better, and would capping the live rules' fair price at it have helped? | `results/oddsportal.json` (once run) |

`results/ask4_split90_days61_90.json`, `results/ask3_split60_one_rating.json` and `results/ask3_with_fades.json`
are earlier passes, kept for the record; the module docstrings say what superseded them.

## The 100 ideas (`hundred/`)

A replay of the current rules on every pre-game sports fill since April, and 100 changes to them: `hundred/PLAN.md`
(written first), `hundred/RESULTS.md`, and `hundred/run.sh` to run it all again (`requirements-hundred.txt`).

## The 90-day hourly backtest (`hourly/`)

The live rules replayed with a scan every hour from 7:50 AM to 9:50 PM, Sep 26 to Dec 24, against the 13 scans before
them, and 73 changes found on the first 60 days and tested once on the last 30: `hourly/PLAN.md` (written first),
`hourly/RESULTS.md`, and `hourly/run.sh` to run it all again (`requirements-hundred.txt`). `hourly/fewer.py` (Dec 30) picked
the seven scans a day of the 18.

## Our own price for every market (`calls/`)

Twelve ideas that use what the model doesn't, chosen on the games to Oct 31 and tried once on the newer ones: `calls/PLAN.md`
(written first) and `calls/RESULTS.md`. What held up became the live forecast (`sbmodel/forecast.py`). `calls/replay.py` replays the
finished code on 16 weeks of games, `calls/live_check.py` ran it on games nobody had looked at, and `calls/seed.py` made the first part
of its trade history from the tape (`requirements-learn.txt`).

## The sports tape (`tape.py`, `tape_positions.py`, `tape_board.py`)

Every fill on a Polymarket sports game since the V2 exchanges went live (28 Apr 2026), read from the chain: the
`OrderFilled` events of the CTF Exchange and the Neg Risk CTF Exchange, through Envio HyperSync (a free token, the
`HYPERSYNC_API` repository secret), kept to the scored game markets Gamma lists. Each event is one order's fill from
its owner's side (taker order or resting), so every wallet's buys and sells are counted once. The files live on the
repository's `tape` release (catalogue, fills per ~100,000 blocks, the next block to read), never in the database.
Run `tape` in `job.txt`: each run reads for up to ~4.5 hours and starts the next one itself until it reaches the
chain's head. The free HyperSync tier reads ~900 blocks a minute (~10 days for the whole tape), so the last 90 days
go first (`TAPE_RECENT_DAYS`), then the older months. Then run
`tape_board`: every wallet's pre-game picks with raw and lagged CLV against the tape's own close, ROI, and the
tracker's tail test, marking the wallets the tracker doesn't follow (`results/tape_board.json`, and
`data/tape_board.csv.gz` on the branch). Send the best of them to `python -m sbmodel review --wallet ...`.
`pip install -r research/requirements-tape.txt` (hypersync, duckdb).

Until Dec 25 the tape missed Polymarket's third exchange (Protocol V2), where new markets have traded since Nov 2, so it
thinned out from Dec 4 and was all but empty from Dec 18. `tape_positions.py` read the missing part into `pfills-*` files;
`tape.py` now reads all three. The catalogue still leaves out the "- More Markets" events: soccer's totals and spreads.

## Outside game data (`sportsdata.py`)

Sportsbook closing lines, schedules, results, ratings and injury snapshots from two open data projects, for studies
that need more than Polymarket. Install with `pip install -r research/requirements-data.txt`; each table is cached
as parquet under `research/data/external/` (never in the database).

| Sport | Source (package, license) | What's there |
| --- | --- | --- |
| NFL | nflverse (`nflreadpy`, MIT; data CC-BY 4.0) | every game with the closing moneylines, spread and total, rest days, QBs, weather, result |
| College football | SportsDataverse (`sportsdataverse`, MIT) | every game ESPN lists with result; ESPN's spread and total (no moneylines) |
| Men's college basketball | SportsDataverse | games and results; team ratings (adjusted offence, defence, tempo) |
| NHL | SportsDataverse | games and results; pre-game injuries and probable goalies, stamped with when they were first seen |

`sportsdata.match(games, teams, start)` finds the game for a Polymarket title's two teams and start time, and
`book_chance(game, team_is_home)` gives the books' no-vig chance for a side. The closing line is only known at the
start, so in a backtest it is a yardstick (CLV against the books), not an input to the bet.

`oddsportal.py` reads per-bookmaker odds with their history for the NBA, NFL, college football, NHL moneylines and
seven soccer leagues, with OddsHarvester (MIT), and removes the margin with shin (MIT). OddsPortal's terms don't permit
scraping its content, so it collects only with `ODDSPORTAL_OK=1` set. Which books it lists depends on where it runs:
OddsHarvester's own recordings, made from France, have no Pinnacle. Two logged NBA games read from a US cloud
machine (Dec 25) had closing moneylines from four US retail books, no Pinnacle and no odds history, so the study has no
price from when a side was logged and can't answer from there.

`prediction-market-backtesting` (MIT and LGPL-3.0) was looked at for resting against market buys and isn't added: it
replays order books from the PMXT archive, which answered every download from here with a 403 (Dec 25), or from
Telonex ($99 a month). `dash.resting_bids` compares the two on the paper log, and the book recorder keeps the order books
and trades that a queue-position test would need.

Looked at and not used: `nfl_data_py` (deprecated by nflverse for nflreadpy, and pins pandas < 2), `nba_api` (no
injury feed, which ESPN already gives the paper log, and stats.nba.com often refuses cloud machines), Jeff
Sackmann's tennis data (the repositories are gone; the mirror stops at 25 May 2026 and is CC BY-NC-SA, non-commercial
only), and Polymarket's `py-clob-client` (replaced by `py-clob-client-v2`, itself deprecated for
`polymarket-client`; the live book reads need no SDK, and orders only matter for real money).

## Run it

```
# research/data/ filled by the backtest workflow (or copied from a run's artifacts)
pip install -r requirements.txt pandas pyarrow
python -m research.report1      # ~15 min
python -m research.paired       # walks are cached in research/cache/ (~2 min each)
python -m research.pricecheck
python -m research.ask4
python -m research.ask5         # reads the cached walk-forward cards
python -m research.ask6         # reads the cached cards; walks the wallet variants on first use (~5 min each)
pip install -r research/requirements-data.txt
pip install -r research/requirements-odds.txt && playwright install chromium
ODDSPORTAL_OK=1 python -m research.oddsportal   # needs DATABASE_URL
python -m research.book_check   # needs results/signal_cards_main.csv.gz (signal.py) and data/markets.csv.gz
```

## Caveats

- Survivorship: wallets removed by cleanup lost their picks, so the 90 days only hold wallets still tracked.
- A position's stake and average price are its final ones, so one still being built after a run is overstated
  (checked: counting only positions complete before the run keeps the line-move result).
- There is no order-book history, so the spread is assumed; the live fill check reads the real book. The book
  recorder (supabase/functions/book-recorder) keeps it from 11 Dec on.
- The replay's `clv_ask` is the close less the ask, before the taker fee; `ask5.py` reports both.
- The fair price is the Polymarket mid. For NFL moneylines `book_check.py` compares it with the books' no-vig
  close (nflverse): Polymarket's close was within 1.0 point of it on average over 254 sides (Sep 13 to Dec 10,
  correlation 0.998). The other sports have no closing moneylines here.
- About 5% of the replay's sides (12% of the NFL card rows) have a "close" of 0 or 1. Polymarket's prices-history
  fills the window's last, unfinished bucket with the price at request time, so a window ending at the start, read
  after the game settled, carries the result. `prices.py` now keeps only buckets that ended by the window's end
  (Dec 15); results built from the earlier backfill still hold those closes, and `book_check.py` leaves them out.
- Polymarket's lifetime numbers are today's, so the lifetime starting rating can't be replayed without
  look-ahead; the "adjusted" mode removes the tracked bets settled after each run, not the untracked ones.
- 12 Sep to mid-Oct uses hourly prices, so CLV there is coarser.
