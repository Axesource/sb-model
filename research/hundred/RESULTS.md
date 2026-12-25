# 100 improvements: the results (Dec 25)

`PLAN.md` has the data, the replay and the rule for judging, all written before any idea was tested. This file is written
by `write_results.py` from `results/*.json`.

**In one paragraph.** The bettors' picks do beat the closing price, by about 1.2 cents a share over every side. A resting
buy gives that back, because it fills most often when the price is on its way down. The current rules come out between
-0.5 cents a share (a fill needs a trade below our price) and +0.4 (a trade at our price is enough) on the games from
Nov 1 to Dec 13. Five tests together, the strict rule (`sbmodel/strict.py`), move that to between +0.1 and +0.9 on about a
sixth as many bets. That is roughly break-even at worst and a small edge at best. It is not proof of profit.

| Cents a share | Bets a week | Trade below our price | Trade at our price | Return at our price |
| --- | --- | --- | --- | --- |
| Current rules, Jul 13 to Oct 31 | 1,012 | -0.62 ±0.06 | +0.33 ±0.04 | +1.1% ±0.9 |
| Strict rule, Jul 13 to Oct 31 | 174 | -0.20 ±0.14 | +0.72 ±0.11 | +4.5% ±2.2 |
| Current rules, Nov 1 to Dec 13 | 1,131 | -0.51 ±0.08 | +0.43 ±0.06 | +2.4% ±1.4 |
| Strict rule, Nov 1 to Dec 13 | 173 | +0.06 ±0.28 | +0.94 ±0.22 | +4.1% ±4.0 |

Those are over every wallet on Polymarket. On the wallets the tracker follows, 54 bets a week from Nov 1: -0.53 ±0.50 and
+0.76 ±0.37. The ± is one standard error, by game.

**Read these with care.** The five tests were chosen together on the games to Oct 31, but each had already been seen on
its own on the later games, so the later result flatters the rule a little. Only bets from now on are a clean test.
On the 26 filled and priced live bets so far, the 7 the strict rule would keep averaged +3.3% CLV and the 19 it would drop
-1.9% (this check left out the tails-on-each-side test). Both groups have lost money, and the sample is too small to lean
on.

**A correction.** The first run read trades of the same second in no fixed order, so running it again moved some numbers.
The runs since then use the chain's own order, and this file has their numbers;
two full runs gave identical ones. The strict rule's five tests were chosen on
the first run and kept. Tests 11, 15, 20 and 39 came out as HELPED in every run; 23 is now MAYBE, and a search over the
corrected tuning games stops before adding test 15. Ideas close to the line moved between HELPED and MAYBE, so treat those
two as neighbours.

**Verdicts.** HELPED: better than the current rules in both periods, and clear of luck in the second after correcting for
the number of ideas. MAYBE: better in both, not clear of luck. NO: not better in both. UNCLEAR: couldn't be judged on this
data. LEARNED: a measurement, not a change. BUILT: a change to the live pipeline or the record. The gain is in cents a
share, on fills that need a trade below our price, at the setting that did best in tuning.

| # | Idea | Verdict | Gain, tuning / check | In the strict rule | Note |
| --- | --- | --- | --- | --- | --- |
| 1 | Find tails among every wallet on the tape, not only the ones the tracker follows | HELPED | +0.02 / +0.17 |  | Tails the tracker doesn't follow do at least as well as the ones it does. |
| 2 | Luck bar: 1.0, 1.96 (now), 2.5, 3, 4 standard errors | NO | -0.02 / +0.05 |  |  |
| 3 | Look back 30, 60, 90 (now) or 180 days | NO | -0.01 / -0.05 |  |  |
| 4 | Weight recent bets more (30-day half-life) | NO | -0.00 / +0.01 |  |  |
| 5 | Overall bets needed: 50 (now), 100, 200, 400 | NO | -0.01 / -0.01 |  |  |
| 6 | Bets needed in the sport and bet type: 20 (now), 50, 100, 200 | MAYBE | +0.05 / +0.12 |  | Bets needed there: better in both periods, not clear of luck. |
| 7 | Prior that shrinks a bettor's CLV: 50 (now), 100, 200, 500 bets | MAYBE | +0.00 / +0.01 |  |  |
| 8 | Shrink a thin sport record toward the bettor's overall CLV, not toward zero | NO | -0.02 / -0.03 |  |  |
| 9 | Set the fair price from copyable (10-minute lagged) CLV, not CLV at the bettor's own entry | HELPED | +0.08 / +0.32 |  | Overlaps idea 11, which was stronger in tuning. |
| 10 | Use a trimmed mean CLV, so a few huge moves don't make a record | NO | +0.00 / -0.01 |  | Median or trimmed averages: no steady gain. |
| 11 | Require the sport and bet type record itself to clear luck | HELPED | +0.36 / +0.29 | yes | The largest steady gain of any test on the bettor. |
| 12 | Drop the "must be up money" test | NO | -0.03 / -0.08 |  |  |
| 13 | Leave out bettors who mostly rest orders (their CLV is the spread, which we can't copy) | NO | +0.01 / -0.01 |  |  |
| 14 | Weight a bettor's CLV by stake | MAYBE | +0.01 / +0.01 |  |  |
| 15 | Both-sides habit limit: none, 20%, 10% (now), 5% | HELPED | +0.07 / +0.12 | yes |  |
| 16 | Early-selling habit limit: none, 20%, 10% (now), 5% | NO | +0.02 / -0.00 |  |  |
| 17 | Pick tails with a false-discovery correction over all wallets | NO | -0.01 / +0.01 |  |  |
| 18 | Require a positive CLV in both halves of the look-back | NO | +0.04 / -0.06 |  |  |
| 19 | Follow only big bettors: usual stake $100+, $500+, $1,000+ | NO | +0.10 / -0.02 |  |  |
| 20 | Leave out very busy wallets (likely bots): over 20, 50 bets a day | HELPED | +0.04 / +0.04 | yes | 50 a day was the best setting on tuning; 20 a day did as well and went into the rule. |
| 21 | Require 2+ or 3+ tails on the side | MAYBE | +0.21 / +0.05 |  |  |
| 22 | Skip a side when a tail holds the other | NO | -0.00 / +0.10 |  |  |
| 23 | Require more tails for than against | MAYBE | +0.06 / +0.07 | yes |  |
| 24 | Conviction: stake at least 1x (now), 2x, 5x their usual | MAYBE | +0.17 / +0.08 |  |  |
| 25 | Drop the usual-size check | NO | -0.04 / -0.13 |  | Keep the check: bets under a tail's usual size are worse. |
| 26 | Bet against proven losers (fades) | NO | +0.14 / -0.08 |  | Betting against losers loses. |
| 27 | Skip a side fades hold | NO | +0.08 / -0.33 |  |  |
| 28 | Count wallets that copy each other as one | NO | +0.01 / -0.00 |  |  |
| 29 | Copy only bets the tail paid the ask for | MAYBE | +0.04 / +0.05 |  |  |
| 30 | Bettor's price range: skip under 20c, over 80c | MAYBE | +0.03 / +0.01 |  |  |
| 31 | Favourites only, or underdogs only | NO | +0.15 / -0.03 |  |  |
| 32 | Cut sports by their tuning-period result | MAYBE | +0.24 / +0.19 |  | The best five sports in tuning stayed ahead afterwards, but not by more than luck could give. |
| 33 | Leave out spreads | HELPED | +0.01 / +0.09 |  |  |
| 34 | Leave out totals | HELPED | +0.02 / +0.07 |  |  |
| 35 | Esports only | HELPED | +0.05 / +0.46 |  | Small sample; not used. |
| 36 | Leave out soccer | HELPED | +0.02 / +0.04 |  |  |
| 37 | Leave out college sports | MAYBE | +0.00 / +0.02 |  |  |
| 38 | Bets placed at most 2, 6, 12 hours before the start | NO | +0.02 / -0.15 |  |  |
| 39 | Bets placed at least 6, 12, 24 hours before the start | HELPED | +0.06 / +0.12 | yes |  |
| 40 | Main moneylines only | HELPED | +0.09 / +0.19 |  | Real, but once the strict rule is on it only cuts the number of bets. |
| 41 | React in 1, 5, 15, 30 (now), 60, 180 minutes | MAYBE | +0.06 / +0.01 |  |  |
| 42 | Take the ask instead of resting | NO | -0.51 / -0.59 |  | Buying at the ask costs about 1.2 cents a share. Resting is right. |
| 43 | Rest one tick above the bid | NO | -0.04 / -0.05 |  |  |
| 44 | Rest one tick below the bid | HELPED | +0.53 / +0.67 |  | Better CLV on the few that fill, but no better profit. |
| 45 | Rest at the bettor's own entry price | NO | -0.00 / +0.05 |  |  |
| 46 | Cancel an unfilled buy after 1, 3, 6 hours | MAYBE | +0.02 / +0.01 |  |  |
| 47 | Cancel unfilled buys 15, 30, 60 minutes before the start | NO | -0.00 / +0.12 |  | Helped on the later games only, so the strict rule has it as a setting that is off. |
| 48 | Price drop allowed below the bettor's entry: 0%, 1%, 3%, 5% (now), 10% | MAYBE | +0.04 / +0.03 |  |  |
| 49 | Bet only when the price hasn't fallen at all since they bought | NO | -0.01 / -0.06 |  |  |
| 50 | Skip when the price has already run above their entry | NO | +0.09 / -0.01 |  |  |
| 51 | Skip wide spreads (over 2c, 3c) | NO | +0.01 / -0.11 |  |  |
| 52 | Trade only wide spreads (a resting buy earns more there) | UNCLEAR |  |  | Too few bets in the check period to judge. |
| 53 | Need volume in the market before betting ($1k, $10k, $50k) | NO | +0.20 / -0.15 |  |  |
| 54 | Leave out the busiest markets | NO | -0.00 / -0.00 |  |  |
| 55 | Take the ask only in fee-free and low-fee markets | UNCLEAR |  |  | Too few bets in the check period to judge. |
| 56 | Rest first, take the ask near the start if unfilled | NO | -0.65 / -0.72 |  |  |
| 57 | Cancel when the bid falls below our price's level by 2c | UNCLEAR | +0.00 / +0.00 |  | No effect here: a fall of 2 cents has already filled the buy. |
| 58 | Require recent trading (a quote under an hour old) | MAYBE | +0.11 / +0.01 |  |  |
| 59 | Fill test: traded at our price (now) or through it | LEARNED |  |  | The biggest unknown in the whole study. Counting a touch as a fill gives +0.3 to +0.4 cents; needing a trade below our price gives -0.6 to -0.5. |
| 60 | Join only when the last trade was a buy | MAYBE | +0.06 / +0.05 |  |  |
| 61 | Minimum edge 0% (now), 1%, 2%, 3%, 5% | HELPED | +0.06 / +0.12 |  |  |
| 62 | Maximum edge: treat a huge edge as a warning | NO | +0.02 / -0.01 |  |  |
| 63 | Fair price anchored on the market's midpoint, not the bettor's entry | MAYBE | +0.09 / +0.22 |  |  |
| 64 | Fair price as a fitted blend of the bettor's entry and the midpoint | HELPED | +0.08 / +0.10 |  | About as good as the simple rule. The close lands about 37% of the way from the midpoint to the bettor's price. |
| 65 | Confidence minimum 0 (now), 50, 60, 70 | NO | +0.28 / -0.03 |  |  |
| 66 | Quarter and half Kelly instead of full | MAYBE |  |  | Return on stakes at full, half and quarter Kelly: +0.5%, 0.0%, +0.5% in tuning and +0.6%, +2.1%, +2.8% in check. Largest loss from a peak, check: $10,100, $4,500, $2,200. Quarter Kelly fits the edge that is really there. |
| 67 | Flat stakes | MAYBE |  |  | Flat $100 stakes returned +0.9% and +3.5%, against +0.5% and +0.6% at full Kelly. |
| 68 | Cap per game $100, $300, $500 (now) | NO |  |  | A $100 or $300 cap: return no better in both periods. |
| 69 | Cap per bettor per day | MAYBE |  |  | $500 per bettor a day: CLV of the money staked rose from +0.29 to +0.44 cents and from +0.56 to +0.73, but not the return in both. |
| 70 | Cap total money at risk per day | NO |  |  | $2,000 a day leaves too few bets, and lost 7% in tuning. |
| 71 | Skip prices of 80c+, where full Kelly stakes are largest | NO |  |  | No steady gain. |
| 72 | Stake from the expected CLV after a fill, not the raw edge | LEARNED |  |  | Bets that fill get about a quarter of the edge the rules claim, at best. That is the case for quarter Kelly. |
| 73 | Ridge regression of CLV on every signal feature, walk-forward | MAYBE | +0.34 / +0.25 |  |  |
| 74 | Gradient-boosted trees on the same features | HELPED | +0.13 / +0.49 |  |  |
| 75 | Model the chance of a fill, and bet on fill x CLV | HELPED | +0.28 / +0.74 |  |  |
| 76 | Model CLV given a fill (what adverse selection costs) | HELPED | +0.20 / +0.68 |  |  |
| 77 | Add the market's own momentum over the last hour | HELPED | +0.11 / +0.57 |  |  |
| 78 | Add order-flow imbalance (buys less sells) before the bet | HELPED | +0.28 / +0.68 |  |  |
| 79 | Add the bettor's price against the market when they bought | HELPED | +0.32 / +0.65 |  |  |
| 80 | Consensus: sum every tail's evidence on both sides | HELPED | +0.38 / +0.72 |  |  |
| 81 | Closing-price calibration: are favourites or underdogs mispriced at the close? | LEARNED |  |  | The close is well calibrated, so CLV is a fair yardstick. |
| 82 | Learned model on all wallets' flow, not only the tails' | HELPED | +0.25 / +0.75 |  |  |
| 83 | Take the ask only where the learned model beats the ask plus fee | NO | +2.14 / +1.50 |  | Looked like the best idea of all. At prices that really traded it lost 0.2 cents a share in tuning and made 0.2 in check, both within luck: the gain came from out-of-date quotes. Rejected. |
| 84 | Bet the top 5%, 10%, 20% of the model's scores | HELPED | +0.64 / +0.95 |  |  |
| 85 | Check the live database is closed to outsiders | BUILT |  |  | Closed: the public API roles can't read or change the tables. Row-level security is off on most of them, so that rests on permissions alone. |
| 86 | Re-check every resting buy each scan, and cancel ones that no longer have an edge | NO | -0.00 / +0.03 |  |  |
| 87 | Cancel a resting buy when its bettor sells out | NO | -0.00 / -0.00 |  |  |
| 88 | Cancel a resting buy when a tail buys the other side | MAYBE | +0.03 / +0.04 |  |  |
| 89 | Extend the news cancel beyond the NBA with a price-drop cancel | NO | -0.00 / -0.01 |  |  |
| 90 | Record the stricter fill test beside the current one | BUILT |  |  | Built. Each graded side keeps whether the price traded below our buy (rule_extras.filled_below). |
| 91 | Record the midpoint at the decision, so CLV can be split into spread and signal | BUILT |  |  | Built. The midpoint at the decision is kept (rule_extras.mid). |
| 92 | Record how long after the bettor's buy we decided | BUILT |  |  | Built. The bettor's first buy is kept beside our decision (rule_extras.bettor_first_at). |
| 93 | Stop one bettor's bets piling up (three overs from one bettor in one day) | MAYBE | +0.15 / +0.10 |  | Looks useful; left out because it didn't clear the bar. |
| 94 | Compare the filled and the unfilled bets' CLV on the results page's data | BUILT |  |  | Built, in `python -m sbmodel rulerecord`. Live so far: every bet averages +1.7% CLV, the filled ones -0.5%. |
| 95 | Error bars clustered by game on the record | BUILT |  |  | Built, in the same report. |
| 96 | A stop rule: how many bets until the record can tell profit from luck | BUILT |  |  | Built, in the same report: about 10,000 filled bets to prove a 2% edge from profit alone, 1,600 for 5%. |
| 97 | A go-live test on the lower end of CLV, not its average | BUILT |  |  | Built, in the same report: 100 games, and CLV above zero at the bottom of its 95% range. |
| 98 | Log a challenger rule beside the live one | BUILT |  |  | Built. The strict rule's answer is logged on every side whether it decides or not. |
| 99 | Test that the live check and the replay decide the same way | BUILT |  |  | Built. On 1,213 real records the live code and the replay gave the same answer on every one. The first run found 13 that differed, from closes read in play; the live code now leaves those out. |
| 100 | One command that re-runs all of this on new data | BUILT |  |  | Built: `run.sh`. |
