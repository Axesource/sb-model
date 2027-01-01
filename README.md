# SB Model: Polymarket sports bettor tracker

Phase 0/1 of the consensus betting model (paper trading only). It finds several hundred active
Polymarket sports wallets, records every pre-game bet they make, attaches the closing price and the
price we could still get 10 minutes after their entry, and scores each wallet about every 3 hours.

## What a wallet run does (`python -m sbmodel wallets`; once a day `nightly`)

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
   (last before start) and each pick's lagged price (`LAG_SECONDS`, default 600). Polymarket stamps the
   last bucket of the window asked for, and a point it adds just before its end, with the latest price at
   the time of the request, so a window that ended at the start, read after the game, closed at the result
   (29% of 30-minute reads before Dec 15). The window runs one bucket past the start and only buckets that
   ended before its end are kept (`sbmodel.picks.read_history`; the paper log's grading reads the same way);
   closes read the old way that may be wrong are read again (`price_fetches.reading` is 2 once read right).
   - raw CLV = close − their average entry, in points
   - lagged CLV = close − price 10 minutes after their first entry (what we could actually copy)
5. **score**: per wallet: record, staked, P&L, ROI, raw CLV, lagged CLV ± standard error, shrunk edge
   = lagged CLV × n / (n + 150), median stake, by-sport breakdown, and flags. Only sides and totals
   count (moneyline, spreads, totals, esports maps, BTTS): props and other thin markets quote a price
   10–16¢ from where people trade, so their CLV is noise. A pick is also left out when it was mostly
   sold again before the game (`flipped`), bought 25¢+ away from the market (`off_market`, transfers
   between related accounts), bought at 97¢+ (`near_certain`) or on a market Polymarket refunded at 50/50
   (`refunded`: a cancelled or duplicate match, which some wallets buy at 49¢ for a sure cent). Wallet flags
   that exclude: `arb_bot`, `market_maker`, `high_frequency`, `flipper`, `wash`; informational: `in_play`,
   `heavy`, `refunds` (a fifth or more of its bets were refunded).
   Role: `tail` (lagged CLV above the 95% luck range, 1.96 standard errors), `fade` (below it and
   losing money), `neutral`, `thin` (< 50 bets with CLV) or `excluded`. Big bettors (flag `big_bettor`,
   Dec 15): 5 to 49 bets with CLV averaging $10,000+ (`BIG_MIN_BETS`, `BIG_AVG_BET`) are a tail when their
   lagged CLV is above zero and they are up money (a hold when down but lifetime winners), and otherwise
   thin; from 50 bets they are judged like everyone else. Their rating starts small, as any short record's.
   Consistent winners (flag `consistent_winner`, Dec 15) are holds, if not already a tail or hold: 100+
   settled bets, 70%+ won, ROI 5%+ and $1,000+ up, a median price of 70¢ or less (not favourites), CLV not
   clearly below zero and a rating above zero (`WINNER_*` settings). Like other holds they add confidence
   and don't move the card; one whose CLV clears the luck range is a tail.
6. **cleanup**: wallets that add nothing leave, archived first (`sbmodel/cleanup.py`): bots and hedgers,
   settled neutral wallets (150+ bets with CLV and lagged CLV within one standard error of zero, unless they
   made $500k+ lifetime), and, off the profit boards, quiet wallets. A night that would remove more than 5% of
   the wallets removes nothing and leaves it for a manual `cleanup` run. `cleanup --weak` takes out neutral wallets that lose
   to the close over 50+ bets, once and by hand (Hasan, Dec 26), to make room for new ones, and `cleanup --extras` clears old
   daily scores and watcher trades nothing reads. Discovery leaves bots out for good,
   settled neutral wallets for 60 days and quiet ones for 30. Wallets sent by hand for review stay whatever
   their record, unless their trades are too many to read (a bot).
7. Pushes the source leaderboard to the Google Sheet if `GOOGLE_SERVICE_ACCOUNT_JSON` and `SHEET_ID`
   are set.

Each wallet also gets a rating in each sport it bets (its overall rating moved toward its record in that
sport by its number of bets there), and the card uses the rating for the game's sport.

## Hasan's rules: the bets, the alerts and the results (Dec 22)

`sbmodel/rules.py` decides the paper bets, and the alerts and results follow it: Hasan adopted it on Dec 22 in place
of the card's grading and sizing below (its model chance, points, confidence and quarter Kelly). The card goes on
logging only so the two can be compared. Every side a tail holds in the next 36 hours is checked once per run, after
the snapshot: a tail's fair price is its entry x (1 + its average CLV in that sport and bet type x bets / (bets +
50)), my price is a resting buy at the best bid (read then, no fee), edge = fair / my price - 1, and the stake is full
Kelly on the $10,000 bankroll, rounded down, from 0.5 units up to 5 units ($500) a game (3 until Dec 23). A BET needs
a tail with 20+ settled bets there at a CLV above zero, no habit of betting both sides or selling early, a bet at
least its usual size, an edge above zero and my price no more than 5% below its entry. An NBA side the drop alone
would stop is looked up in the league's injury report (Hasan, Dec 23; `sbmodel/nbanews.py`, read with the
`nbainjuries` package): news against the side since the tail first bought is a skip, no such news lets the bet through at
the lower price, and a report that can't be read, or a team that hasn't filed for the game, is still a skip. News is a
change in a player's status. It is against a team's moneyline or spread when one of its players is less likely to play or
one of the other team's likelier; for a total, players going out are against the over and players coming back against
the under. The side's confidence (the chance it beats the no-vig close at my price, from that tail's
past bets: 100 x (hits + 25) / (past bets + 50)) is shown and changes no stake. Each side goes into `rule_picks`, BET
or SKIP with every number and the check that decided it; `dash.rule_card` lists the ones still to come,
`dash.rule_log` all of them, `dash.rule_record` is the record (CLV at my price, fills, P&L) and `dash.rule_confidence`
the monthly check of the score against how often each score band beat the close. The settings are `model_params` rows
named `rule_*`; the cutoffs above are the ones the Dec 22 backtest picked, his choice (he wrote them as a 2%+ edge, a
price at most 3% below and a confidence of 50+ from 50+ past bets, which is what rules.py falls back to without those
rows).

A bet is a resting buy, and waits for its price until the start. Every run first looks at the ones still waiting
(`check_open`): one the price has come down to is marked filled and stays in the record. An NBA one that hasn't filled
is cancelled once the injury report shows news against it since it went in (Hasan, Dec 23: "yes apply that same rule to
buys that haven't filled yet"); news that only helps it leaves it alone (Dec 26: "don't cancel bets for injury news that is
in our favour like curry being available"), and if the report can't be read it stays until the next run. A cancelled buy keeps its row, verdict BET with `check_code` 'cancelled' and the news in `decided_by`. It has no
P&L or CLV in the record, frees its stake for the game's other bets, and the side isn't bet again. Its close is still
graded, to show what cancelling saves or costs.

His test: "Approve the new rules only if the bets they take beat the bets they skip on CLV in the test set. If they
take fewer than 50 bets there, call it inconclusive and keep testing on paper." `python -m sbmodel rulecheck`
(read-only, `sbmodel/rulecheck.py`) is that backtest: every side in the paper log is decided again as of when it was
logged (the tails then, their records from games already started, my price the best bid then, its fill from the paper or
shadow log), the cutoffs are tuned on the oldest 70% and tested once on the newest 30%, and the old card, the new rules
and their skips are compared on bets, average stake, CLV, ROI and the biggest drawdown. On Dec 22 it was inconclusive
(8 filled bets in its test set). He adopted the rules ahead of an answer, on paper, so the test goes on beside the bets:
`dash.paper_test` counts the filled BETs in `rule_picks` against the filled SKIPs, and the weekly check reports it.

**The strict rule** (`sbmodel/strict.py`; on since Dec 25, with quarter Kelly in place of full, both Hasan's choice) adds four tests to a bettor who passes the ones above: CLV a copier
could get in that sport and bet type at least 2.5 standard errors above zero (1.96 until the 90-day hourly backtest,
`research/hourly/RESULTS.md`), 20 bets a day at most, both sides in at most 5% of their markets,
and more tails for the side than against. A fifth, 6 hours or more before the start, was on for four hours that morning:
"Remove the 6 hour rule but leave the extra scans" (Hasan; `strict_min_hours` is 0, and 6 brings it back). In the study's
replay that means about half as many bets again, at 0.1 to 0.2 cents less CLV a share, which is within its error. The
rule came out of the 100-idea study (`research/hundred/RESULTS.md`). Its answer on every side is logged in `rule_extras`, on or off, so it can be judged on bets
made after it was chosen. It decides the bets while `model_params` has
`rule_strict` at 1; 0, or no row, turns it off. The stake is `rule_kelly_fraction` (0.25). `python -m sbmodel rulerecord` (read-only,
`sbmodel/rulerecord.py`) prints the filled bets beside the ones that never filled, the strict rule's beside the ones it would
drop, with errors by game and a go-live test.

**Our own price forecast** (`sbmodel/forecast.py`; Dec 26, off until Hasan turns it on) says how many cents the price of every side,
total and esports map of the next 48 hours will move by the start ("the call"). It reads what every bettor on Polymarket did there,
not only the tails, what each of them has been worth, and what the game's other markets imply, from the public feeds, in about 9
seconds beside the scan. If it fails, the scan goes on and the rules decide without it. Every side the rules decide keeps its call (`rule_extras.call_cents`).
With `rule_forecast` at 1 a side that passes everything else is a BET only if the call is `rule_forecast_min` (0) cents or more, and
one without a call is a SKIP: under $300 bet on the market, or no trade in the game for `rule_forecast_quiet` (50) minutes. In the
study those did no better than the ones the call was against. The kinds of market it doesn't read, soccer's totals and spreads above
all, are decided without it. Stopped sides are followed like the bets, so the record shows what stopping them saved or cost. The forecast also makes paper bets of its own (`forecast_bets`; `model_params` `forecast_bets` 0 stops
them): a resting buy at the best bid on every side with a call of 1 cent or more, 3+ hours before the start, no tennis, a quarter
Kelly, $500 a game. They are apart from the rules' bets, and no alert is sent for them. Each is followed as if first in line, behind
the shares that were there, and last in line. `python -m sbmodel forecastrecord` (read-only) prints all of it, and `forecast` works out
one scan's calls and prints only their numbers. Once a week the forecast learns again (`sbmodel/forecast_learn.py`,
`.github/workflows/learn.yml`) from the trade history on the repository's `forecast` release, to which it first adds the games played
(`sbmodel/forecast_store.py`); a new model is published only if last week's calls came out without its having seen them, and one over
30 days old is not used. What was tested and what it found: `research/calls/RESULTS.md`.

**The paper results restarted on Dec 25, 2:54 AM Toronto**, when the strict rule and quarter Kelly went on ("Reset the
paper bet stats to when the new rules were implemented with quarter kelly"; they had restarted once before, on Dec 22).
They count the BETs in `rule_picks` placed from `paper_start` on (`decided_at`; `model_params`, seconds since 1970:
1798185256), on both pages and in `rulerecord`. Earlier bets stay listed, marked "Old rules", and count in no total; 0
counts every BET of the rules again. Both pages run their own queries (the artifacts' datasets): the views
`dash.rule_card`, `dash.paper_test`, `dash.paper_bets` and `dash.paper_results`, named here for them, were never put in the
database.

## The card and the bet rule (only logged, to compare, since Dec 22)

`dash.best_bets` scores both sides of every market the tails, holds and fades hold in the next 36
hours: our chance = the Polymarket mid moved in log-odds by their summed pushes (times `push_scale`). A hold's push
counts `hold_weight` and a fade's `fade_weight`, both 0: the backtest found fades added nothing to the tails, and
since Dec 15 holds (role `light_tail`: wallets that beat the close and are lifetime winners but down over the 90
days) only add confidence, as Hasan asked; they counted half before. A hold whose 90 days turn up money is a tail at
the next wallet run. The bet
rule is the price check: our chance beats the cost of our whole stake (its average fill from the live CLOB
order book, plus the taker fee) by `min_edge_pts` (2), and the whole stake fills with its worst price within
`max_fill_gap_pts` (2¢) of the mid. `dash.card` sizes the bets and the paper log grades them
(`sbmodel/grading.py`). The stake is a quarter Kelly from our chance at a smaller push, `kelly_push_scale` (0.5):
in the replay, the edges at push 1 ran 1 to 2.5 points above the CLV the bets got after the fee, and the ones at
0.5 matched it (`research/ask5.py`). A bet is at most 5% of the bankroll, and all bets on one game together at most
5% (both 1% until Dec 15, when Hasan raised them). There is no daily limit since Dec 15 (Hasan took the 3%-a-day cap
off; a `max_day_pct` row brings one back). The fill check still buys $100 (`fill_check_pct`), the size the bet rule
was fitted at, so a bigger bet on a thin book may not all fill at the price the card shows.
A bet logged with no stake is logged again, at the price then, the first time the card gives it a stake.
The settings are in the `model_params` table; the walk-forward backtest that
set them is in `research/` (see `research/README.md`).

**How a bet goes in** (`resting_bids`, on since Dec 14): a resting buy for the stake at the best bid when the bet
is logged, cancelled at the start. Makers pay no fee, so the replay found it worth about 2% of ROI over taking
the ask. It counts as filled if the price traded down to the bid before the start; one that never filled is
no bet (no CLV, ROI or P&L, and the go-live gate leaves it out). The bet rule and the stake are still worked
out at the taker's cost, so a bet is the same side the replay chose. `dash.resting_bids` compares the two ways
in: the fill rate (and a stricter test, a tick below the bid), CLV at the bid, and what taking the ask would
have got on the same bets. Set `resting_bids` to 0 to take the ask again.

**Postponed and cancelled games**: a game Polymarket moves 3+ hours later stays a bet (the market stays open for
the new date), so its pick moves to the new start and is graded at that start's close. A game Polymarket refunds
at 50/50 (cancelled, or not played in time) is void: what the refund paid stays in P&L (a few dollars either way,
from buying under or over 50¢), but it is no pick for the record, CLV, calibration, the 100-pick reviews or the
go-live gate (`dash.golive.void_picks`, `dash.grading.void`; the paper log shows it as void).

**Games that begin early**: some esports matches and small leagues start hours before the time Polymarket first gave (4 of 352
games from Dec 22 to 26, by three to six hours). Every scan reads the coming games' starts again and takes off the ones that
have begun (`catalogue.refresh_started`), so that a game in play isn't bet. Bets are graded at the real start: a buy the price
reached only after it never filled, and a side decided after it is no bet.

**Paper switches** (each 0, off, until live data backs it): `skip_spreads` leaves spread markets out of the bet
rule, `fade_veto` skips a side the fades hold, and `max_tail_rank` (20) counts only the best-rated tails. Every
side is measured for them whatever they are set to (`dash.sides_scored`: `fades_hold`, `edge_top20`), the shadow
log keeps those measures, and `dash.switches` compares each switch and their mixes against the live rule on the
same graded sides. Turn one on only when its row beats the live rule by more than two standard errors. Its last
two rows compare the live rule with the rule before Dec 15, holds at half weight (`edge_holds_half`), on the sides
logged since.

**Confidence** (0 to 100, shown, not the rule): 10 per 0.75 points of edge (at most 50), +10 for 3 or more tails
on the side and +20 for 5 or more, +10 if fades hold the other side, +10 if holds back this side, −20 if a top-20
tail holds the other side.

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

The dispatcher (`supabase/functions/dispatcher`, set up by `sbmodel/dispatch.sql`) starts this repository's runs on
time. GitHub's schedule fires its slots hours late or drops them (Dec 12-14: no scheduled run started between 11:20
AM and 8 PM Toronto), so pg_cron calls the dispatcher at 23 and 59 minutes past every hour, and at the slot times,
Toronto time, it starts the workflow through GitHub's API: `auto` at 5:23, 8:23 and 11:23 AM, `pregame` at 1:23,
3:23, 4:59, 6:23, 7:23 and 9:23 PM (1:23 and 4:59 PM since Dec 15), and at 12:23 PM too on weekends. It skips a slot
when a run started in the last 20 minutes. It needs the Edge Function secret `GITHUB_DISPATCH_TOKEN` (Setup); until
that is set it only notes each slot in `dispatch_log` (its slots are older than the schedule below: set them to that when the
token is added), and a Claude scheduled task starts the timed runs instead.

**The schedule** (`sbmodel/schedule.py`; Hasan, Dec 25 to 30; Toronto time) has two kinds of run:
- *Bet scans* (`pregame`), 7 a day: 2:41, 6:41 and 9:50 AM, and 12:50, 2:50, 6:50 and 10:41 PM. "Cut bet scans and only keep the
  necessary and good times" (Dec 30): they are the best seven of the 18 he had (hourly from 7:50 AM to 9:50 PM, and three at
  night). They are the only runs that place bets. A scan reads the tracked wallets' new bets, refreshes the card, logs new
  bets and sends them, cancels unfilled NBA buys on injury news against them and grades finished games; it never finds,
  scores or removes a wallet. Two Claude scheduled tasks, one for the times at :50 and one for those at :41, start them on
  the minute, since GitHub starts its own timed runs 4 to 10 hours late.
- *Wallet runs* (`wallets`), about every 3 hours, day and night ("the scans every 3 hours or so finding new wallets and
  regrading current wallets/bets"): find new wallets, read every tracked wallet's new bets, settle them, get their
  closing prices, score every wallet, grade the paper bets, and check the open buys (filled, or off on injury news). They
  place no bets. The first from 5 AM on is the day's `nightly`, which also applies the schema, takes out wallets that add
  nothing and games past the retention, and gives the tables' space back. The scheduled tasks ask for one after each scan, and
  GitHub's timer asks at no set time (six lines, about 25 starts a day, no Claude usage), between the night's scans too. Both
  use `--if-stale`: it runs one only if the last started 160 minutes ago or more and no scan is due within 40 minutes or was due in the last 3, and a long one stops
  reading before the next scan.

Why these seven: `research/hourly/fewer.py` tried every set of the 18 times over 90 days (`research/hourly/RESULTS.md`). They
keep 84% of the bets that filled and all of the closing line value; an eighth, at 7:50 PM, would keep 3% more, and each one
after it 1 to 3%. Of the tails of Dec 30, over 45 days, they catch 361 of the 431 sides all 18 catch, and 323 of the 359 caught
25 minutes or more before the start, when a buy still fills. Wallet runs come as often as before: with GitHub's asks of Dec 26
to 30, seven a day either way. Between 6:50 PM and a 10 PM start an open NBA buy gets its injury check from a wallet run.

Bet alerts (`sbmodel/alerts.sql`): the Claude scheduled task calls `claim_rule_alerts()`, which returns each BET of
Hasan's rules that hasn't been sent, as a ready line (the bettor's price, my price, the fair price, the edge, the
confidence, the stake in units and dollars and the check that decided it), and marks it sent in `rule_alerts`,
including one decided in the last 24 hours whose game started before the task ran ("already started"). The task posts
the lines in the project as they are. Until Dec 22 it called `claim_bet_alerts()`, for the old card's staked bets.

Discord alerts (`sbmodel/discord.py`, Dec 25): the run that logs a BET of Hasan's rules sends it to his Discord channel
at once, through the channel's webhook (the secret `DISCORD_WEBHOOK_URL`; without it nothing is sent): the limit price,
stake, confidence, the bettor's and fair prices, the edge and the bettor's record. Each bet goes once
(`discord_alerts`, apart from the project posts' `rule_alerts`), and a failed send is tried again by the next run.
A bet sent and then cancelled on injury news gets a second message, and bets logged before the secret was set aren't sent.
`discordtest` sends a test message, and with `--last` the latest bet.

Discord track record (`sbmodel/discord_record.py`, Dec 25): a second channel (the secret `DISCORD_RECORD_WEBHOOK_URL`)
gets the bets that settled, with the record after them, from every run that grades, and the record once a day from 9 AM
Toronto: net units, cash, ROI, record, win rate, settled bets, bankroll, average stake, streak, CLV, biggest drawdown,
open bets and results by sport. It counts as the dashboard does, from `paper_start`. `discordtest --record` sends it now.

Reflex picks (`sbmodel/reflex.py`, Dec 29): paper bets at sportsbooks, found on Reflex Odds in a Claude session, on the
same Discord channels as the bets above but with their own $10,000 bankroll and record; nothing in the rules' record counts
them. A Claude session writes each pick to `reflex_picks` with its price, book and grade (A stakes 2 units, B 1, C half),
and the price and grade don't change afterwards. Every bet scan and wallet run sends the new ones, grades finished games by
ESPN's final scores and posts what settled with the Reflex record; `python -m sbmodel reflex` does it at once. Each pick is
a card colored by its grade, with bars for our side's share of the big bets, of the resting money and of the books that
moved; `reflex --again` sends the open ones once more. A pick that stops passing the scan before its game is taken back
(Dec 30): the next run says so once, with the reason, in the new bets' channel, and from then on it isn't graded or counted,
but if the game starts before that message could go, the pick stands. Every record post says when finished games are checked
next, and from 9 AM Toronto the Reflex record goes out once a day whether or not anything settled.

Phone alerts (`sbmodel/notify.py`): off. On Dec 16 Hasan chose to keep the alerts in Claude, so no `NTFY_TOPIC`
secret is set and nothing is sent. With one set, the run that logs a bet would push it to the phone at once
through ntfy (a free phone app), each bet once (`bet_pushes`), a failed send tried again by the next run;
`notifytest` sends a test alert, and a tap on an alert opens the bets sheet.

The bets sheet in Claude ("SB Model bets", `dash.paper_bets` and `dash.paper_results`): every paper bet since the
restart, read live each time it opens. Open bets (not started, in play or awaiting a result) with my price, the
bettor's and fair prices, stake, edge and confidence, then the history with the close, CLV, result and P&L, a sport
filter, and the totals. A bet carried over from the old card is marked "Old rules" and shows no fair price, edge or
confidence, since the card worked those out another way. Its Fill column says whether an open limit order has filled
yet: every wallet run and bet scan (and `fills` on its own) reads each open resting buy's prices since it went in and
applies grading's fill test to what has traded so far (`check_open_fills`), keeping the lowest price seen; grading still
decides at the start. The dashboard ("SB Model picks") lists the decisions still to come (`dash.rule_card`), the results
and the test.

Other commands: `init-db`, `discover`, `sync`, `picks`, `score`, `report`, `validate`
(phase 0 test: our P&L vs Polymarket's own on the same markets, for 20 wallets, should be within 2%),
`dbstats` (table sizes and where the space goes), `prune` (drop props and markets nobody picked, then
`VACUUM FULL`; run it if the database nears 500 MB), `sheetrows` (the Sources tab rows as JSON),
`inspect --wallet 0x…` and `apispec` (debugging), `newscheck` (what the NBA's injury report says for the coming bets
and price drops, and how past price drops did with news and without). Near the free plan's 500 MB, run `prune` and `cleanup` with
`--no-compact`: `VACUUM FULL` needs room for a second copy of each table, and the plain vacuum frees the deleted
rows' space for new ones instead.

Wallets sent by hand: `review --wallet <0x address, polymarket.com profile link or @name>` (any number of
`--wallet`; `sbmodel/review.py`). Each wallet is tracked for good (`discovered_via` 'manual', left alone by the
cleanup), its all-time sports profit is looked up on Polymarket's board at any rank (the nightly refreshes it),
its last 90 days are read (past the usual 440 MB hold-back, up to `DB_REVIEW_MAX_MB`, 485), its games' price
histories are fetched and it is scored into the latest scores day, so a tail counts on the card at once. Each
input prints one `REVIEW {...}` line: tail, hold, fade, neutral, too few bets, bot or hedger, bot, no bets, not
read yet or not found, with the numbers behind it. A wallet the review added that has no game bets at all (not a
sports bettor, or not one lately) isn't kept ("no bets ...; not tracked"). Send the wallets in the project chat and
Claude runs it. Candidates from the research tape (`research/tape_board.py`) go through the same
review with `--via tape`: tagged 'tape', not 'manual', so the cleanup can drop the ones that don't hold up on our own
scoring (sync's 440 MB hold-back keeps their first reads from filling the database). Quiet candidates, with no bets
in the last 30 days, go in with `--via hold` instead (Hasan, Dec 20): tagged 'hold', they stay tracked while they
don't bet, so the nightly reads them again as soon as they do. A bot, hedger or settled neutral wallet still goes.

Each nightly ends with a plain vacuum, then `trim` (`sbmodel/prune.py`), which deletes nothing: the holes deleted
rows leave still count toward the 500 MB (and toward sync's 440 MB hold-back) until the files shrink, so the small
tables are rewritten whole (`VACUUM FULL`) and picks, tokens and markets shrink in place: each round moves the rows
in a table's last pages into the holes earlier in it (one statement deletes and re-inserts the same rows, so readers
always see every row), and vacuum cuts the emptied pages off the end. No second copy of a table is needed, unlike
`VACUUM FULL`. Then bloated indexes are rebuilt. `trim` also runs on its own. Scoring reads only the last `LOOKBACK_DAYS` (90) of games, and the nightly deletes games older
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
- Edge Function secret `GITHUB_DISPATCH_TOKEN` (Supabase → Edge Functions → Secrets), for the dispatcher: a
  fine-grained token for this repository only, with Actions: read and write
  ([pre-filled form](https://github.com/settings/personal-access-tokens/new?name=sb-model+dispatch&description=Supabase+starts+the+sb-model+runs+on+time&expires_in=366&actions=write);
  pick "Only select repositories" and sb-model). No redeploy is needed; `dispatch_log` shows the next slot's result.
- Optional, off by choice (Dec 16): phone alerts. Install the ntfy app, subscribe to a topic name only you know (it
  works as a password: make it long and random, letters, digits, `-` and `_`), and store the same name as the
  repository secret `NTFY_TOPIC`. Then run `notifytest` from the Actions tab to check the phone gets it.
- Optional: Discord alerts. In Discord, open Server Settings → Integrations → Create Webhook, pick the channel, then
  Copy Webhook URL, and store it as the repository secret `DISCORD_WEBHOOK_URL`. It works as a password: never put it in
  a file, an issue or a log (this repository is public). Then run `discordtest` from the Actions tab.
  A second webhook, for the track record's channel, goes in `DISCORD_RECORD_WEBHOOK_URL`.
- Run the workflow by hand from the Actions tab (`nightly` with limit `25` for a quick first test).
  The timed runs are under "The schedule" above.

Settings live in `sbmodel/config.py` and can be overridden with environment variables of the same name.

## Tests

```
pip install -r requirements.txt -r requirements-learn.txt pytest
TEST_DATABASE_URL=postgresql://... pytest -q
```
