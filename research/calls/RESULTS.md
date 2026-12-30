# Our own price for every market: results (Dec 26, 2026)

`PLAN.md` was written before any game from Nov 1 on was looked at. This page is what came out, the misses included. "Older"
is the games of Sep 7 to Oct 31, which the study was built on; "newer" is Nov 1 to Dec 24, looked at once. Cents are a share,
from the price paid to the last midpoint before the start. ± is one standard error, by game. "First in line" counts a resting
buy as filled once anyone sells at its price, "last in line" only once a trade goes below it. A real buy is in between.

## In short

- **We can now say which way a price will move before the start.** Our forecast ("the call") reads what every bettor on
  Polymarket did, not only the tails. In each of the 16 weeks, where it said a cent or more (1.3 on average) the price went 0.9
  to 1.5 cents that way.
- **It picks out the live rule's better bets.** The ones it is for beat the close by more than the ones it is against, or can't
  price: 0.7 to 1.3 cents first in line in the replay, and 3.0 ±1.2 on Hasan's real bets since Dec 22. It would have stopped 41%
  of those, and more than half in the replay.
- **It can make bets of its own**, two to three times as many as the live rule: +1.1 to +1.3 cents first in line, +0.2 last in
  line. What they earn depends on the place in line, so they go on paper first.
- **By results nothing is proven yet.** Wins and losses are too noisy: the bets it stops won as often as the ones it keeps.

## The twelve ideas

| # | Idea | Older | Newer | Verdict |
| --- | --- | --- | --- | --- |
| 1 | Every bettor's flow (error the call makes without it) | +0.061 ±0.010 | +0.083 ±0.011 | **Holds**, 7.8 errors |
| 2 | One joint weight for every wallet | +0.029 ±0.007 | +0.035 ±0.008 | **Holds**, 4.4 |
| 3 | The game's other markets | +0.061 ±0.009 | +0.083 ±0.010 | **Holds**, 8.5 |
| 4 | Team ratings from past closes | +0.013 ±0.007 | +0.001 ±0.007 | Fails, 0.1. Left out |
| 5 | Bet any call of 1c+ at the scans: first / last in line | +0.94 ±0.09 / -0.23 ±0.19 | +1.13 ±0.11 / -0.11 ±0.23 | Just short |
| | ... less the live rule, same weeks | +0.78 ±0.23 / +0.70 ±0.35 | +0.66 ±0.22 / +0.58 ±0.35 | last in line 1.7 errors, needed 2 |
| | ... what makers who really bought there got | +0.56 ±0.08 | +0.59 ±0.10 | |
| 6 | The same, looked at again every 10 minutes | +1.02 ±0.08 / +0.10 ±0.16 | +1.25 ±0.10 / +0.25 ±0.21 | **Holds** |
| 7 | Live bets with a call of 1c+, less the others | +1.23 ±0.54 / +2.08 ±0.79 | +1.32 ±0.46 / +1.17 ±0.57 | **Holds**, 2.9 |
| 8 | Live bets the call is against, less the others | -1.25 ±0.47 / -1.31 ±0.66 | -1.30 ±0.35 / -0.55 ±0.49 | **Holds**, 3.7 |
| 9 | Bid a cent over the best bid when the gap is 2c+ | | -0.08 ±0.68 (59 fills, real quotes) | Fails |
| 10 | Take the ask where the call beats it and the fee by 0.5c | +0.63 ±0.29 | +1.05 ±0.35 | Not proven, see below |
| 11 | Totals follow the day's other totals (slope) | +0.279 ±0.042 | -0.077 ±0.059 | Fails |
| 12 | A second learner for what a filled buy is worth, best 50,000: gain | +0.17 / +0.07 | -0.04 / -0.07 | Fails |

Idea 10 passes its test, but only on the prices of the replay. On the real quotes the live system logged it had 41 sides at
+0.49 ±1.02, and buying every call of 1c+ at the real ask lost 0.86 ±0.23. It isn't used.

## The live rule's bets

Every bet the live rule (2.5 errors, strict tests) would have made on every tail on Polymarket, with the call worked out at the
moment of the bet. "Against or none" is a call below zero, or no call: under $300 bet on the market, or a game that hasn't
traded in 50 minutes.

| | Bets | First in line | Last in line | Return expected from the close, first / last | Results, first in line |
| --- | --- | --- | --- | --- | --- |
| Older, forecast for | 608 | +0.50 ±0.27 | -0.85 ±0.41 | +0.9% / -1.5% | -0.1% ±3.6 |
| Older, against or none | 741 | -0.16 ±0.30 | -0.98 ±0.41 | -0.7% / -2.0% | +4.6% ±2.7 |
| Newer, forecast for | 500 | +1.31 ±0.22 | +0.06 ±0.33 | +2.3% / +0.1% | +5.8% ±4.9 |
| Newer, against or none | 1,000 | -0.03 ±0.28 | -1.04 ±0.37 | -0.2% / -1.9% | +5.0% ±3.1 |

**Hasan's real bets, on the games of Dec 22 to 25.** The 54 that weren't cancelled and have a closing price, each with the call it
would have had when it was placed, from a model that had seen no game after Dec 21:

| | Bets | Filled | The filled ones, to the close | Won | P&L |
| --- | --- | --- | --- | --- | --- |
| Forecast for | 32 | 17 | +1.18 ±0.68 | 6 of 16 | -$1,664 |
| Against or none | 22 | 15 | -1.87 ±1.01 | 6 of 15 | -$1,585 |

The gap is 3.0 ±1.2 cents; labels dealt at random give one as big 1.4% of the time. This was worked out afterwards, once. From now on every
side keeps its call, and `forecastrecord` prints the comparison.

**The other side of it.** All the rule's bets in the replay won 2.2 ±0.9 cents more than their closing price says, and the ones
the call stops as much as the rest (+2.4 ±1.1 and +1.8 ±1.5). Over every pick on Polymarket, sides bought by the best bettors
(1 to 2 cents of copyable CLV) won 1.2 ±0.5 cents more than the close before Nov 1 and 0.9 ±0.5 after. If that is real, the
stopped bets are worth zero to a cent or so, not a loss: stopping them makes the average bet better and changes the total
little. The close is still the better yardstick, since it settles in weeks what results need over a year for.

## The forecast's own bets

**In money**, a quarter Kelly on $10,000, $50 at least and $500 a game, on the games as they ran:

| | Bets a day | Expected from the close, older / newer | Results, older / newer |
| --- | --- | --- | --- |
| Live rule, first in line | 18 | -0.0% / +0.6% | +2.6% ±2.2 / +5.3% ±2.7 |
| Live rule, last in line | 12 | -1.8% / -1.4% | +3.5% ±2.5 / +2.0% ±3.3 |
| Calls of 1c+ at the scans, first in line | 66 / 51 | +2.2% / +2.9% | +0.0% ±1.8 / +3.7% ±2.4 |
| Calls of 1c+ at the scans, last in line | 28 / 21 | -0.1% / +0.2% | -2.6% ±2.8 / +1.1% ±3.3 |
| Every 10 minutes, first in line | 105 / 79 | +2.6% / +3.0% | +1.3% ±1.4 / +2.7% ±1.8 |
| Every 10 minutes, last in line | 42 / 31 | +0.9% / +0.5% | -1.9% ±2.3 / -0.2% ±2.6 |

**The finished code, replayed** (`replay.py`: the trees learned every two weeks on what had been played, calls of 1c or more):

| | Older, first / last in line | Newer, first / last in line |
| --- | --- | --- |
| At the scans | +0.86 ±0.10 / -0.27 ±0.19 | +0.98 ±0.12 / -0.33 ±0.22 |
| ... 3+ hours before the start, no tennis (what goes on paper) | +1.09 ±0.12 / +0.15 ±0.22 | +1.32 ±0.13 / +0.22 ±0.25 |
| Every 10 minutes | +0.91 ±0.09 / -0.04 ±0.17 | +1.11 ±0.10 / +0.02 ±0.21 |
| ... 3+ hours before the start, no tennis | +1.12 ±0.11 / +0.28 ±0.24 | +1.49 ±0.12 / +0.66 ±0.28 |

**On games nobody had looked at** (`live_check.py`, on GitHub): Dec 25, 12:00 UTC to Dec 26, 15:00, read from Polymarket's public
feeds by the live code, with a call every hour. 115 markets got a call of 1c or more. It said 1.40 on average and the price went
2.33 ±0.43 that way. The buys got +2.94 ±0.47 first in line (18) and +3.17 ±1.59 last in line (3).

The next day (to Dec 27, 15:00 UTC, with the same model, a day older by then) did it again: 163 markets in 47 games, said 1.48, went
2.61 ±0.48. The buys got +1.82 ±0.86 first in line (28) and -2.0 ±1.5 last in line (2). Two days say the calls work on new games. They
say little about what a buy gets, which hangs on so few fills.

**At 7 scans a day.** Everything above looks for bets at the 18 scans a day of late December. Since December 30 there are 7
(`research/hourly/RESULTS.md`). The same replays at those times, first / last in line (`replay.py` prints both; its 18 came out within
0.1 cents of the tables above):

| | Older | Newer |
| --- | --- | --- |
| The forecast's own bets (1c or more, 3+ hours before the start, no tennis) | +1.15 ±0.13 / +0.10 ±0.25 | +1.14 ±0.14 / +0.11 ±0.24 |
| ... how many filled, for 100 at the 18 scans | 80 / 92 | 81 / 101 |
| The live rule's bets, forecast for | +0.83 ±0.29 / -0.42 ±0.45 | +1.36 ±0.27 / -0.13 ±0.41 |
| The live rule's bets, against or none | +0.04 ±0.30 / -0.78 ±0.40 | -0.04 ±0.27 / -1.02 ±0.37 |

A bet gets as much, and there are fewer of them. Over both periods the live bets it is for beat the others by 1.06 ±0.28 first in line
(0.94 ±0.27 at the 18 scans), and it is for 35% of them (39%).

## What was tried to break it (newer games, calls of 1c or more every 10 minutes, first / last in line)

- **By week**: first in line above zero in all 16 weeks, older and newer.
- **By sport**: esports +1.63 / +0.78, NBA +1.20 / -0.11, NFL +1.08 / -0.58, college football +1.49 / +0.92, college basketball
  +1.07 / +0.26, soccer +1.05 / +0.01, NHL +1.04 / -0.94. **Tennis fails**: -0.47 / -2.53.
- **By hours to the start**: under 2 hours +0.55 / -0.45, 2 to 6 hours +1.34 / +1.33, 12 to 24 hours +1.55 / +0.53.
- **Stale prices**: with both prices under 15 minutes old, +1.55 / +0.56, so it isn't old prices catching up.
- **Luck**: with each game's call given a random side, -0.45 to -0.58 / -1.57 to -1.80. The side the call is against, -1.38 / -2.17.
- **Real order books**, sides the live system logged from Dec 11 on, at the bid it saw: call of 1c or more +1.26 ±0.29 / +0.47
  ±0.39, call against +0.41 ±0.16 / -0.65 ±0.24. **But** of the 463 of those the live rule's own tests pass, the 96 with a call
  of 1c or more got no more than the rest (+0.22 ±0.55 against +0.20 ±0.15 for all of them).
- **The close**: the last midpoint, the last trade and the average of the last 15 minutes rank everything the same way.
- **Matches that began before the start Polymarket gives**: without the markets that look like it (the price moved over 20 cents in
  the last three hours, over 15 in the last one, or closed as a result, whichever way), the finished code's calls at the scans got
  +0.91 / -0.06 on the older games and +1.08 / -0.07 on the newer ones, a little more than with them. They don't make the numbers.

## Settled after the look, so to be judged on new games only

- The forecast's own bets leave out tennis and the last 3 hours. The older games alone show the hours; tennis is mostly the newer ones.
- A live bet with no call is stopped like one the call is against. Such bets did no better, in both periods.
- A live bet passes at a call of zero or more, not 1c: that would leave one bet in ten.
- Soccer's totals and spreads (Polymarket's "- More Markets" events) weren't in the study's trades, so the forecast doesn't read them. The
  rules decide them without it. None has been a bet since Dec 22.

## Tried afterwards, on the older games only, and dropped there

None of these showed anything on Sep 7 to Oct 31, so the newer games weren't looked at for them.

- **Taking back an unfilled bet of the rule** at the first scan whose call is against it: the fills it avoids were 0.34 ±0.55 cents below
  the others first in line, 0.24 ±0.86 last in line. Over half of the bets would be taken back at some point, most of them filled by then or
  never filling.
- **Taking buys off 15 to 120 minutes before the start**: +0.15 to +0.21 first in line, against +0.16 left until the start.
- **Staking by the call** instead of the bettor's fair price: +0.9% ±0.5 on the money first in line against +0.9% ±0.6, and flat stakes
  got +1.0% ±0.6. The rule's own edge says nothing about how far a bet beats the close (slope 0.11 ±0.35).

## What was built

- `sbmodel/forecast.py`, at every bet scan: the call on every market of the next 48 hours, in about 9 seconds beside the scan. It is
  logged with every side the rules decide (`rule_extras.call_cents`). With `rule_forecast` at 1 in `model_params` a bet also needs the
  call not to be against it; it is 0, off, until Hasan turns it on. The forecast's own bets go on paper (`forecast_bets`) with three
  fills each: first in line, behind the shares that were there, last in line. No alert is sent for them.
- `sbmodel/forecast_learn.py`, once a week (`.github/workflows/learn.yml`): adds the games played to the trade history on the `forecast`
  release, learns again, and publishes only if last week's calls came out without having seen them. About 4 minutes, no database.
- `python -m sbmodel forecastrecord` prints how the live bets did by what the call said, and the forecast's own bets.
- Games that began early. A dress rehearsal on the real feeds with a throwaway database (seven scans, 62 paper bets) ran without an error,
  and turned up a Dota match that had begun six hours before the time we had for it; 4 of 352 games since Dec 22 had, by three to six
  hours. Every scan now takes the games that have begun by Polymarket's clock off the card, and a buy is graded up to the real start.

It uses signals 1 to 3. Every 10 minutes did better than the scans, but needs a machine that is always on, which GitHub isn't.

## Running it again

`python -m research.calls.replay` repeats the finished code's tables from the trades on the release (`requirements-learn.txt`). The study's
own scripts and the ones that compared the feeds with the chain ran on the raw tape and a working folder, and were left out of the
tree: [the scripts as they ran](https://github.com/Axesource/sb-model/tree/4aa4ddd8f4480d0090dcf400c8912b105b371fa3/research/calls/study),
[the feed check](https://github.com/Axesource/sb-model/blob/5a7bf673bf4a7e5684e96ea0e16c371d7ab89f77/research/api_check.py). The release's
first part came from the tape (`seed.py`).
