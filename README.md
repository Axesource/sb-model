# SB Model: Polymarket sports bettor tracker

Phase 0/1 of the consensus betting model (paper trading only). It finds several hundred active
Polymarket sports wallets, records every pre-game bet they make, attaches the closing price and the
price we could still get 10 minutes after their entry, and scores each wallet every night.

## What runs each night (`python -m sbmodel nightly`)

1. **discover**: wallets from the sports leaderboards (month and all-time by P&L, month by volume,
   week by P&L) plus every wallet that made a $1,000+ trade in the 40 biggest settled games of the last
   14 days. The second source is how losing wallets get in; the leaderboard only shows winners.
2. **sync**: each wallet's trades since the last run (`/v2/activity`, 90 days back on first sync).
   Only trades on sports *games* are kept (Gamma market has a game start time). A wallet with more
   than 25,000 trades in a run (counting every market, not just sports) is synced as `heavy`: its
   positions name the sports games it bet, and only those games' trades are read. A wallet with more
   than 30,000 positions in one status, or 150,000 sports trades, is a bot: flagged `high_frequency`
   and dropped.
3. **picks**: raw trades are not stored, and only the markets that are scored are: sides and totals
   of sports games (`MAIN_LINES`), and only once some wallet holds a pick in them. That keeps the data
   inside the free 500 MB database. Each sync adds the new trades to one row per wallet per outcome
   token: pre-game buys and sells (the pick), in-play totals (for the P&L check only), stake, average
   price and estimated taker fee. Settled from Gamma's final prices; P&L assumes the pre-game position
   was held to settlement, which is what we would copy. A row with at least $5 of pre-game buys counts
   as a pick.
4. **prices**: once a game starts, one `/v2/prices-history` call per token gives the closing price
   (last before start) and each pick's lagged price (`LAG_SECONDS`, default 600).
   - raw CLV = close − their average entry, in points
   - lagged CLV = close − price 10 minutes after their first entry (what we could actually copy)
5. **score**: per wallet: record, staked, P&L, ROI, raw CLV, lagged CLV ± standard error, shrunk edge
   = lagged CLV × n / (n + 150), median stake, by-sport breakdown, and flags. Only sides and totals
   count (moneyline, spreads, totals, esports maps, BTTS): props and other thin markets quote a price
   10–16¢ from where people trade, so their CLV is noise. A pick is also left out when it was mostly
   sold again before the game (`flipped`), bought 25¢+ away from the market (`off_market`, transfers
   between related accounts) or bought at 97¢+ (`near_certain`). Wallet flags that exclude: `arb_bot`,
   `market_maker`, `high_frequency`, `flipper`, `wash`; informational: `in_play`, `heavy`.
   Role: `tail` (lagged CLV above the 95% luck range, 1.96 standard errors), `fade` (below it and
   losing money), `neutral`, `thin` (< 50 bets with CLV) or `excluded`.
6. Pushes the source leaderboard to the Google Sheet if `GOOGLE_SERVICE_ACCOUNT_JSON` and `SHEET_ID`
   are set.

Each wallet also gets a rating in each sport it bets (its overall rating moved toward its record in that
sport by its number of bets there), and the card uses the rating for the game's sport.

## The card and the bet rule (paper only)

`dash.best_bets` scores both sides of every market the tails, lighter tails and fades hold in the next 36
hours: our chance = the Polymarket mid moved in log-odds by their summed pushes (times `push_scale`). A lighter
tail's push counts half and a fade's `fade_weight` (0: the backtest found fades added nothing to the tails). The bet
rule is the price check: our chance beats the cost of our whole stake (its average fill from the live CLOB
order book, plus the taker fee) by `min_edge_pts` (2), and the whole stake fills with its worst price within
`max_fill_gap_pts` (2¢) of the mid. `dash.card` sizes the bets and the paper log grades them
(`sbmodel/grading.py`). The settings are in the `model_params` table; the walk-forward backtest that set
them is in `research/` (see `research/README.md`).

Other commands: `init-db`, `discover`, `sync`, `picks`, `score`, `report`, `validate`
(phase 0 test: our P&L vs Polymarket's own on the same markets, for 20 wallets, should be within 2%),
`dbstats` (table sizes and where the space goes), `prune` (drop props and markets nobody picked, then
`VACUUM FULL`; run it if the database nears 500 MB), `sheetrows` (the Sources tab rows as JSON),
`inspect --wallet 0x…` and `apispec` (debugging). Near the free plan's 500 MB, run `prune` and `cleanup` with
`--no-compact`: `VACUUM FULL` needs room for a second copy of each table, and the plain vacuum frees the deleted
rows' space for new ones instead.

Each nightly ends with a plain vacuum. Scoring reads only the last `LOOKBACK_DAYS` (90) of games; with
`RETAIN_DAYS` set (0, off, by default), the nightly also deletes games older than that many days, with their
picks and price histories, keeping any market in the paper log. Every row that `cleanup`, `prune` or the
retention deletes is first kept as a gzipped CSV (research/extract.py's columns) on the repository's `archive`
release; if that upload fails, nothing is deleted (`sbmodel/archive.py`).

## Setup

- Secret `DATABASE_URL`: Supabase Session pooler connection string (Settings → Secrets and variables → Actions).
- Optional: secret `GOOGLE_SERVICE_ACCOUNT_JSON` and variable `SHEET_ID` for the Sheets push.
- Run the workflow by hand from the Actions tab (`nightly` with limit `25` for a quick first test).
  It also runs every day at 10:00 UTC.

Settings live in `sbmodel/config.py` and can be overridden with environment variables of the same name.

## Tests

```
TEST_DATABASE_URL=postgresql://... pytest -q
```
