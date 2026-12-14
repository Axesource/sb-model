# SB Model: Polymarket sports bettor tracker

Phase 0/1 of the consensus betting model (paper trading only). It finds several hundred active
Polymarket sports wallets, records every pre-game bet they make, attaches the closing price and the
price we could still get 10 minutes after their entry, and scores each wallet every night.

## What runs each night (`python -m sbmodel nightly`)

1. **discover**: wallets from the sports leaderboards (month and all-time by P&L, 1,000 each; month by
   volume, 300; week by P&L, 500) plus every wallet that made a $1,000+ trade in the 40 biggest settled games
   of the last 14 days. The second source is how losing wallets get in; the leaderboard only shows winners.
   The profit boards turn up the most tails (17% of the ranked wallets from the all-time board, 11% from the
   month and week boards, 4% from big games), so the month and week boards were deepened on Dec 14.
2. **sync**: each wallet's trades since the last run (`/v2/activity`, 90 days back on first sync).
   Wallets already read go first, stalest first; first reads come after, the likeliest tails first (a recent
   profit board, then lifetime profit), and wait while the database is near its limit (`DB_STOP_NEW_MB`).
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
6. **cleanup**: wallets that add nothing leave, archived first (`sbmodel/cleanup.py`): bots and hedgers,
   settled neutral wallets (150+ bets with CLV and lagged CLV within one standard error of zero, unless they
   made $500k+ lifetime), and, off the profit boards, quiet wallets. A night that would remove more than 5% of
   the wallets removes nothing and leaves it for a manual `cleanup` run. Discovery leaves bots out for good,
   settled neutral wallets for 60 days and quiet ones for 30.
7. Pushes the source leaderboard to the Google Sheet if `GOOGLE_SERVICE_ACCOUNT_JSON` and `SHEET_ID`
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
(`sbmodel/grading.py`). The stake is a quarter Kelly from our chance at a smaller push, `kelly_push_scale` (0.5):
in the replay, the edges at push 1 ran 1 to 2.5 points above the CLV the bets got after the fee, and the ones at
0.5 matched it (`research/ask5.py`). The settings are in the `model_params` table; the walk-forward backtest that
set them is in `research/` (see `research/README.md`).

**How a bet goes in** (`resting_bids`, on since Dec 14): a resting buy for the stake at the best bid when the bet
is logged, cancelled at the start. Makers pay no fee, so the replay found it worth about 2% of ROI over taking
the ask. It counts as filled if the price traded down to the bid before the start; one that never filled is
no bet (no CLV, ROI or P&L, and the go-live gate leaves it out). The bet rule and the stake are still worked
out at the taker's cost, so a bet is the same side the replay chose. `dash.resting_bids` compares the two ways
in: the fill rate (and a stricter test, a tick below the bid), CLV at the bid, and what taking the ask would
have got on the same bets. Set `resting_bids` to 0 to take the ask again.

**Paper switches** (each 0, off, until live data backs it): `skip_spreads` leaves spread markets out of the bet
rule, `fade_veto` skips a side the fades hold, and `max_tail_rank` (20) counts only the best-rated tails. Every
side is measured for them whatever they are set to (`dash.sides_scored`: `fades_hold`, `edge_top20`), the shadow
log keeps those measures, and `dash.switches` compares each switch and their mixes against the live rule on the
same graded sides. Turn one on only when its row beats the live rule by more than two standard errors.

The shadow log (`card_shadow`) keeps every side the card shows with an edge at every run, bet or not, with the
taker's price for the whole stake and the bid a resting buy would join; it is graded like the paper log, plus
whether that resting buy would have filled. `dash.shadow_margins` shows what each margin (0 to 3 points) would
have got, taking the stake or resting at the bid, so the margin can be set from live data.

The fast trigger (`supabase/functions/tail-watch`, set up by `sbmodel/fastwatch.sql`) runs every minute from
pg_cron: it reads the tails' newest trades and paper-bets a market the first time one buys a side of it before
the game. Since Dec 14 that bet is a resting buy at the best bid (`entry` 'bid'): taking the ask lost about a
point a bet after the fee. `fast_report` shows its results.

The order-book recorder (`supabase/functions/book-recorder`, set up by `sbmodel/books.sql`) saves the top 5
levels of every watched side's order book each minute until its game starts, and every trade in those markets,
to the private Storage bucket `books` (outside the database), for modelling resting-order fills. Runs are logged
in `book_runs`; `book_storage` shows the space used by day.

Other commands: `init-db`, `discover`, `sync`, `picks`, `score`, `report`, `validate`
(phase 0 test: our P&L vs Polymarket's own on the same markets, for 20 wallets, should be within 2%),
`dbstats` (table sizes and where the space goes), `prune` (drop props and markets nobody picked, then
`VACUUM FULL`; run it if the database nears 500 MB), `sheetrows` (the Sources tab rows as JSON),
`inspect --wallet 0x…` and `apispec` (debugging). Near the free plan's 500 MB, run `prune` and `cleanup` with
`--no-compact`: `VACUUM FULL` needs room for a second copy of each table, and the plain vacuum frees the deleted
rows' space for new ones instead.

Each nightly ends with a plain vacuum. Scoring reads only the last `LOOKBACK_DAYS` (90) of games, and the nightly deletes games older
than `RETAIN_DAYS` (100), with their picks and price histories, keeping any market in the paper log. Every row that `cleanup`, `prune` or the
retention deletes is first kept as a gzipped CSV (research/extract.py's columns) on the repository's `archive`
release; if that upload fails, nothing is deleted (`sbmodel/archive.py`).

## How fast a tail's edge fades, and the fast trigger (paper only)

`python -m sbmodel.edgedecay measure` (workflow `edge`, run by pushing to its branch) takes every pre-game buy by
a tail or lighter tail in the last 90 days and records the market price just before the trade, then +2, +5, +10
and +30 minutes, +2 hours, at the next nightly run (10:17 UTC), at the first nightly whose card lists the game (the
card holds games starting in the next 36 hours), at the first run of the full schedule (the nightly and the four
pre-game runs) that lists it, and at the pre-game close. It writes nothing to the database; the rows go to
`out/edge_trades.csv.gz` and the log. Polymarket keeps 1-minute prices for about 7 days, 5-minute prices for about
60 days and 30-minute prices after that, so a step counts only when its price was sampled within 5 minutes of its
time. `python -m sbmodel.edgedecay oos 30` is the out-of-sample check: it names tails from the bets on games before
the last 30 days only (as the scoring would have then, without the lifetime record) and measures their trades in
those 30 days.

The fast trigger is a Supabase Edge Function, `supabase/functions/tail-watch`, that pg_cron calls every minute
(tables in `sbmodel/fastwatch.sql`). It reads every tail's and lighter tail's newest trades from the Data API and,
the first time one of them buys a side or total before the game (at least $20 on that side, priced 3-97c, in a
market with a bid and ask at most 5c apart), paper-bets that market once, reading the exchange's book right then:
$100, or $50 for a lighter tail. Until Dec 14 the bet took the best ask (`entry` 'ask'); since then it is a resting
buy at the best bid, cancelled at the start (`entry` 'bid'), because taking the ask lost about a point a bet after
the fee. Later tails on the same side are listed as backers, on the other side as against. Once the game starts it
records the closing price and CLV (`clv`: close minus the ask; `clv_mid`: close minus the midpoint when we saw it;
`clv_net`: after the taker fee; `clv_maker`: for the resting buy at the bid, counted only if the price later traded
down to it), and once the market settles the result and P&L (`bet_pnl` in `fast_report` is the entry's own). The
view `fast_report` lists the bets, with how many seconds after the tail's buy we saw it. It never places an order.
Its tables grow by well under 1 MB a day: `fast_runs` keeps 7 days and `fast_trades` 30.

Deploy: apply `sbmodel/fastwatch.sql`, enable `pg_net` and `pg_cron`, keep a random key in Vault as
`tail_watch_key`, deploy the function with JWT verification off (it checks that key itself), and schedule:

```sql
select cron.schedule('tail-watch', '* * * * *', $$
  select net.http_post(
    url := 'https://<project-ref>.supabase.co/functions/v1/tail-watch',
    headers := jsonb_build_object('Content-Type', 'application/json',
      'x-watch-key', (select decrypted_secret from vault.decrypted_secrets where name = 'tail_watch_key')),
    body := '{}'::jsonb, timeout_milliseconds := 60000)
$$);
-- pg_cron logs every run; keep 3 days of that log
select cron.schedule('tail-watch-cleanup', '17 4 * * *',
  $$delete from cron.job_run_details where end_time < now() - interval '3 days'$$);
```

Stop it with `select cron.unschedule('tail-watch');`.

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
