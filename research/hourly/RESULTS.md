# The 90-day hourly backtest: the results (Dec 26)

`PLAN.md` has the replay and the rules for keeping a change, written before any change was tested. The tables come from
`write_results.py`. All ± here are 95% ranges, by game, unless they say otherwise.

**No proven edge.** With the live rules and the tracked wallets, 1,522 buys over 90 days, 1,097 filled, returned +0.4%
(±5.3), or +$575. CLV was +1.08% (±0.50) if a trade at our price fills us, and -0.53% (±0.72) if it takes a trade below our
price. In the live log so far 56.5% of buys filled, between the two counts (65.6% and 40.9% on the same buys), so the true
CLV is probably near zero to slightly positive.

**One change of 73 passed: copyable CLV 2.5 standard errors above zero, from 1.96** (`strict_min_z`).

| | Filled | W-L | Profit | ROI | CLV | CLV, harsh count | Largest drawdown |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Last 30 days, before | 311 | 184-127 | +$1,271 | +3.7% ±10.5 | +0.99% ±0.74 | -1.01% | -$1,479 |
| Last 30 days, after | 227 | 140-87 | +$1,249 | +5.0% ±12.1 | +1.60% ±0.78 | -0.32% | -$977 |
| 90 days, before | 1,097 | 620-452 | +$575 | +0.4% ±5.3 | +1.08% ±0.50 | -0.53% | -$3,353 |
| 90 days, after | 802 | 472-311 | +$4,585 | +4.0% ±6.1 | +1.35% ±0.60 | -0.26% | -$1,419 |

On the last 30 days the CLV gain is +0.61 (±0.52) and the ROI gain +1.3 (±6.3). It is weak evidence:

- 27 changes went to the test, so one passing by luck alone is quite possible.
- 2.25 and 2.75 also gain CLV there (+0.44 ±0.36, +0.57 ±0.57); 3.0 doesn't hold (ROI -3.8, and lower CLV on every wallet).
- On every wallet on Polymarket the gain is about nothing (+0.07 ±0.35).
- Under the old 13 scans the CLV gain is alike (+0.51 ±0.57) but ROI falls by 4.3 points in those 30 days.
- It takes about a quarter of the bets away.

**The last 30 days aren't unseen.** The 100-idea study, which the strict rule came from, had judged its ideas on Nov 1 to
Dec 13. Only bets from now on are a clean test.

## The strict rule and the 100 ideas on the completed history

The tape missed most new markets from Dec 4 and nearly all from Dec 18 (see "What the replay can't see"). With it
complete, the 100-idea study was run again to Dec 24 (cents a share, ± one standard error, every wallet):

| | Trade below our price | Trade at our price | Return at our price |
| --- | --- | --- | --- |
| Rules without the strict rule, Nov 1 to Dec 24 | -0.63 ±0.07 | +0.27 ±0.05 | +1.5% ±1.2 |
| Strict rule with its 6-hour test, Nov 1 to Dec 24 | -0.10 ±0.23 | +0.90 ±0.18 | +4.6% ±3.3 |
| Strict rule as it runs now, Nov 1 to Dec 24 | -0.30 ±0.18 | +0.70 ±0.13 | +1.3% ±2.6 |

**The rule as the study built it still holds up.** Its lead (0.53 and 0.63 cents) is about what the first run had (0.57 and 0.51). On
Dec 14 to 24 alone, which the study never saw, it made -0.23 ±0.49 and +0.84 ±0.39, against -0.77 ±0.17 and +0.01 ±0.12
without it, on 197 sides.

**The version that runs now, without the 6-hour test, is less sure.** On those same 11 days it made -0.55 ±0.34 and +0.41
±0.26 on every wallet, and on tracked wallets -0.79 ±0.34 and +0.27 ±0.30, no better than going without (-0.57 ±0.16,
+0.24 ±0.12). In the hourly replay on tracked wallets its CLV lead is +0.11% (±0.45) over the 90 days and -0.05% (±0.71)
over the last 30; on every wallet +0.36% (±0.38) and +0.08% (±0.69). It cuts losses and drawdown by cutting bets, but
better bets aren't proven. The hourly replay doesn't back the 6-hour test by itself either: it lost CLV on the first 60 days
(-0.06 ±0.41), so it wasn't tested further.

**Of the strict rule's five ideas,** the CLV test (11), the busy-wallet test (20) and the 6-hour test (39) are HELPED as
before, and more tails for than against (23) is MAYBE as before. The both-sides limit at 5% (15) goes from HELPED to MAYBE.
Of the others, no spreads (33), no totals (34) and moneylines only (40) go from HELPED to MAYBE; bets the tail paid the
ask for (29), skipping prices that ran up (50), joining when the last trade was a buy (60), taking the ask where the
learned model beats it (83) and a cap on one bettor's bets (93) go to HELPED; 6 and 24 go from MAYBE to NO; 10, 13, 16, 19, 26
and 65 from NO to MAYBE; 52, 55 and 57, once unclear, are MAYBE, NO and NO. None of that calls for a change to the live
rules now. `research/hundred/RESULTS.md` keeps the first run.

## The scan schedule

The old 13 scans did better than the 15 of today: +1.55% CLV against +1.08% (difference 0.47 ±0.33) and +2.8% ROI against
+0.4% (2.5 ±3.1). What the new schedule lost is the night. Adding scans to today's 15:

| Tracked wallets, 90 days | Filled | Profit | ROI | CLV | CLV gain | CLV gain, last 30 days |
| --- | --- | --- | --- | --- | --- | --- |
| Today's 15 | 1,097 | +$575 | +0.4% | +1.08% | | |
| and 2:41 AM | 1,221 | +$2,284 | +1.3% | +1.25% | +0.17 ±0.21 | +0.53 ±0.36 |
| and 6:41 AM | 1,167 | +$2,570 | +1.6% | +1.14% | +0.06 ±0.10 | +0.23 ±0.25 |
| and 10:41 PM | 1,137 | +$1,935 | +1.2% | +1.16% | +0.08 ±0.13 | +0.16 ±0.24 |
| and all three | 1,286 | +$4,299 | +2.4% | +1.33% | +0.25 ±0.23 | +0.71 ±0.42 |

This wasn't in the plan, so it is a lead, not a test. The schedule is Hasan's choice and nothing here changes it.

### Fewer scans (Dec 30)

"Cut bet scans and only keep the necessary and good times" (Hasan). `fewer.py` tried every set of the 18 times live then, with
the live rule (2.5 standard errors) but no injury reports and no forecast. CLV dollars are the stakes times their CLV.

| Tracked wallets, 90 days | Filled | Of all 18 | Profit | ROI | CLV | CLV dollars |
| --- | --- | --- | --- | --- | --- | --- |
| All 18 | 841 | 100% | +$8,917 | +7.4% ±5.6 | +1.90% ±0.55 | $1,837 |
| **The 7 kept** | 709 | 84% | +$7,138 | +7.0% ±6.2 | +2.04% ±0.59 | $1,869 |
| The 11 cut, on their own | 654 | 78% | +$6,151 | +6.4% ±6.2 | +1.48% ±0.59 | $1,240 |
| The 7 and 7:50 PM | 729 | 87% | +$6,931 | +6.6% ±6.1 | +2.07% ±0.58 | $1,915 |
| Without 12:50 PM | 686 | 82% | +$7,248 | +7.3% ±6.3 | +2.11% ±0.61 | $1,807 |
| Five: 2:41, 6:41, 9:50 AM, 6:50, 10:41 PM | 640 | 76% | +$7,111 | +7.6% ±6.5 | +2.21% ±0.63 | $1,823 |

- 2:41 AM and 6:41 AM are in nearly every good set of any size, then 9:50 AM and 10:41 PM. The night's scans are the first look
  at what tails bought since the evening, on esports and tennis that start before breakfast.
- The seven rank first of the 31,824 sets of seven on filled bets (tracked and every wallet, with and without the football and
  baseball that is ending, and the last 30 days) and CLV dollars together. That is the same data they were chosen on. Chosen for
  the filled bets on one half of the days, a set of seven keeps 81 to 85% of them on the other, against 71 to 77% for a typical
  seven. CLV dollars don't carry over like that, so they count for less in
  the ranking.
- Fewer scans are fewer bets, not better ones: the CLV gain, +0.14 ±0.25, may be nothing, and the profit was $1,779 less.
- All 16 bets since the paper restart had one of the seven between the bettor's first buy and the start.

## What the replay can't see

- **The gap in the tape, now filled.** Polymarket moved new markets to a third exchange (Protocol V2) from Nov 2, which
  the tape didn't read. `research/tape_positions.py` read it (all but 6 blocks). `research/tape.py` reads it from here on.
- **18% of the tails' bets aren't in it**: mostly totals and spreads of soccer games, which Polymarket lists as separate
  "More Markets" events, and some small tennis. They are left out, not guessed.
- **The best bid** is read from the resting orders that traded. Against 846 live picks it is within 1c on 84% and 2c on 95%,
  0.28c too low on average.
- **Fills.** The two counts agree with the live log on most buys (73% for the generous one) and bracket its fill rate. In 81%
  of the filled bets enough traded at or below our price to fill the whole stake.
- **Wallets** are graded once a day here, not about every 3 hours, on games that started 6 hours or more before.
  Many tracked wallets were added in December because of these same 90 days, so the tables also give every wallet.
- **Injury news** is available for the NBA only (3,197 of 4,080 half-hour marks): it cancelled 63 buys and let 32 price drops
  through. Other sports have none, as live.
- **Fees**: a resting buy pays none. 25 filled bets were void and count for nothing in W-L or CLV.
- **Filled bets are the worse ones.** Buys that filled averaged +0.90% CLV and those that didn't +6.93%.
- Losing bets averaged -0.10% CLV at 52c, winning ones +1.64% at 60c.

## The record

|  | Bets | Filled | W-L | Profit | ROI | CLV | Largest drawdown | CLV, harsh count |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Live rules, 90 days | 1,522 | 1,097 (72%) | 620-452 | +$575 | +0.4% ±5.3 | +1.08% ±0.50 | -$3,353 | -0.53% ±0.72 |
| First 60 days | 1,062 | 786 (74%) | 436-325 | -$696 | -0.6% ±6.1 | +1.12% ±0.64 | -$3,353 | -0.37% ±0.88 |
| Last 30 days | 460 | 311 (68%) | 184-127 | +$1,271 | +3.7% ±10.5 | +0.99% ±0.74 | -$1,479 | -1.01% ±1.11 |
| Without the strict rule, 90 days | 7,839 | 5,210 (66%) | 2817-2306 | -$2,758 | -0.4% ±2.4 | +0.97% ±0.22 | -$8,076 | -1.02% ±0.31 |
| Old 13 scans, 90 days | 1,594 | 1,215 (76%) | 702-481 | +$4,867 | +2.8% ±4.9 | +1.55% ±0.53 | -$2,194 | -0.17% ±0.72 |
| Old 13 scans, last 30 | 463 | 334 (72%) | 200-133 | +$1,986 | +5.5% ±9.7 | +2.04% ±0.87 | -$908 | +0.01% ±1.17 |
| On the hour, 8 AM to 9 PM, 90 days | 1,364 | 1,001 (73%) | 578-404 | +$2,795 | +2.0% ±5.5 | +1.19% ±0.57 | -$2,114 | -0.40% ±0.80 |
| Every wallet on Polymarket, 90 days | 2,758 | 1,857 (67%) | 1103-702 | +$9,670 | +3.5% ±3.5 | +1.03% ±0.43 | -$2,437 | -0.70% ±0.59 |
| Every wallet, last 30 | 929 | 609 (66%) | 367-235 | +$2,986 | +3.8% ±6.5 | +0.50% ±0.79 | -$1,960 | -1.78% ±1.09 |

## Scan

| Scan | Bets | Filled | W-L | Profit | ROI | CLV | CLV, harsh count |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 7:50 AM | 369 | 251 | 146-99 | +$1,991 | +5.4% ±10.9 | +0.94% ±1.25 | -1.33% |
| 8:50 AM | 94 | 69 | 38-29 | -$674 | -7.0% ±20.8 | +2.17% ±2.60 | +1.61% |
| 9:50 AM | 162 | 121 | 71-48 | +$862 | +4.8% ±16.9 | +1.83% ±1.45 | +1.01% |
| 10:50 AM | 65 | 37 | 24-12 | +$823 | +16.3% ±23.0 | +0.73% ±2.24 | -0.52% |
| 11:50 AM | 74 | 57 | 27-28 | -$1,028 | -12.0% ±20.8 | -0.27% ±2.10 | -1.47% |
| 12:50 PM | 87 | 56 | 29-27 | -$774 | -10.2% ±23.3 | +1.72% ±1.10 | +0.88% |
| 1:50 PM | 78 | 53 | 26-26 | -$1,428 | -21.2% ±23.8 | +1.32% ±1.68 | -0.19% |
| 2:50 PM | 55 | 43 | 24-18 | -$251 | -5.4% ±23.5 | +1.82% ±2.56 | +0.28% |
| 3:50 PM | 65 | 47 | 28-18 | +$310 | +4.5% ±30.3 | -0.05% ±2.14 | -2.63% |
| 4:50 PM | 96 | 72 | 38-31 | +$229 | +2.3% ±19.0 | +0.36% ±1.47 | -2.34% |
| 5:50 PM | 79 | 61 | 40-17 | +$1,345 | +15.5% ±18.7 | -0.57% ±2.08 | -2.91% |
| 6:50 PM | 76 | 57 | 32-25 | -$85 | -1.1% ±25.3 | +1.56% ±1.67 | +0.11% |
| 7:50 PM | 82 | 66 | 34-31 | -$982 | -12.5% ±21.8 | +2.71% ±1.70 | +0.76% |
| 8:50 PM | 67 | 50 | 32-18 | +$996 | +14.6% ±23.6 | +1.41% ±2.18 | +0.64% |
| 9:50 PM | 73 | 57 | 31-25 | -$758 | -9.0% ±23.0 | -0.27% ±2.51 | -1.58% |

## Sport

| Sport | Bets | Filled | W-L | Profit | ROI | CLV | CLV, harsh count |
| --- | --- | --- | --- | --- | --- | --- | --- |
| cs2 | 504 | 438 | 240-177 | -$2,194 | -3.6% ±8.0 | +1.26% ±0.83 | -0.24% |
| nba | 274 | 184 | 94-90 | +$817 | +4.1% ±19.9 | +1.12% ±1.18 | -0.47% |
| atp | 145 | 91 | 66-23 | +$1,490 | +7.0% ±12.0 | -0.25% ±1.33 | -0.93% |
| nhl | 91 | 76 | 40-36 | -$345 | -4.1% ±22.8 | +1.16% ±0.82 | -1.83% |
| dota2 | 93 | 65 | 47-18 | +$1,527 | +17.2% ±20.8 | +2.96% ±1.87 | +1.30% |
| lol | 61 | 55 | 27-27 | -$1,531 | -14.2% ±20.3 | +0.39% ±1.77 | -2.24% |
| nfl | 61 | 50 | 27-23 | +$120 | +2.3% ±27.3 | +0.37% ±1.57 | -3.25% |
| cfb | 84 | 44 | 27-17 | +$824 | +21.5% ±28.4 | +2.01% ±1.22 | +0.85% |
| val | 20 | 19 | 4-15 | -$988 | -59.8% ±37.5 | +1.31% ±2.66 | +0.48% |
| itf | 63 | 18 | 11-7 | -$494 | -10.2% ±32.2 | -2.15% ±5.21 | -2.74% |
| cbb | 67 | 17 | 12-5 | +$568 | +29.5% ±40.8 | +2.01% ±1.71 | +0.50% |
| wta | 23 | 15 | 10-4 | +$449 | +14.9% ±19.1 | -0.52% ±2.60 | -0.79% |
| mlb | 12 | 10 | 7-3 | +$308 | +43.0% ±63.0 | +2.38% ±2.52 | -0.35% |
| ufc | 8 | 8 | 3-5 | -$28 | -4.0% ±89.2 | -4.50% ±32.16 | -7.86% |
| mls | 2 | 2 | 1-1 | -$67 | -42.4% ±149.0 | +5.42% ±2.72 |  |
| per1 | 2 | 2 | 2-0 | +$159 | +89.1% ±38.4 | +1.46% ±13.01 |  |
| bkjpn | 4 | 1 | 0-1 | -$195 |  |  |  |
| bra | 3 | 1 | 1-0 | +$71 |  |  |  |
| wnba | 1 | 1 | 1-0 | +$83 |  |  |  |

## Bet type

| Bet type | Bets | Filled | W-L | Profit | ROI | CLV | CLV, harsh count |
| --- | --- | --- | --- | --- | --- | --- | --- |
| moneyline | 1024 | 799 | 453-322 | -$2,936 | -2.4% ±5.6 | +1.11% ±0.61 | -0.32% |
| totals | 280 | 148 | 83-65 | +$2,704 | +17.3% ±21.2 | +1.37% ±1.28 | -0.58% |
| spreads | 148 | 97 | 56-41 | +$830 | +8.2% ±22.5 | +0.02% ±1.22 | -2.01% |
| map_handicap | 62 | 50 | 26-23 | -$197 | -4.8% ±25.3 | +2.30% ±1.93 | -0.28% |
| child_moneyline | 8 | 3 | 2-1 | +$173 | +51.7% ±83.8 | -7.41% ±12.42 | -12.85% |

## Confidence

| Confidence | Bets | Filled | W-L | Profit | ROI | CLV | CLV, harsh count |
| --- | --- | --- | --- | --- | --- | --- | --- |
| <55 | 54 | 42 | 29-10 | +$420 | +9.1% ±16.9 | +1.91% ±2.54 | +1.84% |
| 55-64 | 494 | 382 | 226-147 | -$628 | -1.3% ±8.6 | +0.65% ±0.96 | -1.12% |
| 65-74 | 645 | 492 | 256-227 | -$3,519 | -5.1% ±8.1 | +1.43% ±0.70 | -0.33% |
| 75+ | 329 | 181 | 109-68 | +$4,302 | +13.1% ±12.2 | +0.82% ±1.00 | -0.43% |

## Edge at the bet

| Edge at the bet | Bets | Filled | W-L | Profit | ROI | CLV | CLV, harsh count |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0-2% | 194 | 167 | 114-51 | -$840 | -4.7% ±8.7 | +1.08% ±0.72 | -0.46% |
| 2-3% | 352 | 251 | 159-91 | +$1,676 | +6.0% ±9.2 | +0.32% ±1.13 | -1.67% |
| 3-5% | 577 | 385 | 214-164 | +$958 | +1.8% ±8.0 | +1.07% ±0.75 | -0.59% |
| 5-8% | 332 | 244 | 110-125 | -$1,227 | -3.1% ±11.8 | +1.54% ±1.24 | -0.08% |
| 8%+ | 67 | 50 | 23-21 | +$8 | +0.1% ±26.9 | +3.08% ±3.41 | +2.41% |

## Time before the start

| Time before the start | Bets | Filled | W-L | Profit | ROI | CLV | CLV, harsh count |
| --- | --- | --- | --- | --- | --- | --- | --- |
| <30m | 145 | 72 | 35-36 | -$576 | -6.8% ±22.5 | +0.75% ±0.49 | -0.00% |
| 30-60m | 30 | 22 | 14-7 | +$353 | +11.5% ±27.1 | +1.45% ±2.03 | +0.13% |
| 1-2h | 116 | 81 | 41-37 | -$1,696 | -15.2% ±19.5 | +0.78% ±1.14 | -1.35% |
| 2-4h | 174 | 124 | 71-48 | +$365 | +2.2% ±13.7 | +1.33% ±1.33 | -0.59% |
| 4-8h | 275 | 205 | 119-81 | +$1,013 | +3.4% ±11.9 | +1.38% ±0.87 | -0.13% |
| 8-16h | 512 | 374 | 217-149 | +$2,401 | +4.7% ±9.6 | +1.64% ±0.81 | -0.10% |
| 16h+ | 270 | 219 | 123-94 | -$1,284 | -3.9% ±11.6 | -0.11% ±1.68 | -1.40% |

## Price

| Price | Bets | Filled | W-L | Profit | ROI | CLV | CLV, harsh count |
| --- | --- | --- | --- | --- | --- | --- | --- |
| <35c | 61 | 51 | 12-38 | -$266 | -7.9% ±46.4 | +3.48% ±4.06 | +1.99% |
| 35-50 | 414 | 316 | 146-167 | +$1,236 | +4.1% ±14.5 | +1.08% ±1.08 | -1.29% |
| 50-65 | 600 | 420 | 235-171 | -$309 | -0.6% ±9.3 | +1.32% ±0.74 | -0.14% |
| 65+ | 447 | 310 | 227-76 | -$87 | -0.1% ±6.5 | +0.36% ±0.65 | -0.80% |

## Wallet (the 20 with the most filled bets, of 85)

| Wallet | Bets | Filled | W-L | Profit | ROI | CLV | CLV, harsh count |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0xc9bfc7986767173b4f1c3fc9b2c6b255fc7381c0 | 143 | 120 | 80-39 | +$944 | +7.6% ±11.8 | +0.48% ±1.04 | -1.29% |
| 0xb21bcc4615f7e0e15030c415def696d5936988f9 | 79 | 70 | 28-38 | -$975 | -10.6% ±22.9 | +2.80% ±2.58 | +1.63% |
| 0x73c8778bd6d53f53ec8adbaafe5dceb5eb1fe1b1 | 120 | 64 | 38-26 | +$1,678 | +24.2% ±35.6 | +2.32% ±2.59 | +0.91% |
| 0x3e04fbc51adb75418129f6ce2091ae633070564d | 64 | 53 | 25-28 | -$495 | -7.3% ±27.3 | +0.93% ±1.09 | -1.79% |
| 0xaa76255de9e6cd8cd1c6563655940028cd148b54 | 66 | 44 | 33-11 | +$624 | +5.0% ±14.0 | +0.27% ±1.55 | -0.07% |
| 0x860de674888bdb09e9d00ce0a18fb76fc20802ed | 41 | 39 | 24-15 | -$402 | -4.7% ±20.2 | +0.32% ±1.72 | -0.01% |
| 0x8670e47714f0abd10e2ac62f8594713d2578b34b | 43 | 37 | 23-14 | -$67 | -1.4% ±26.0 | +0.32% ±2.60 | -1.10% |
| 0x6b97ebe911d7f2e5e3e8c4a0faad4a5c7c0b8d30 | 38 | 36 | 20-15 | -$242 | -5.1% ±25.8 | -0.99% ±2.55 | -4.11% |
| 0xc2494b32d65dea3a3a80712589d10bc5733f8a61 | 50 | 34 | 13-20 | -$437 | -10.5% ±51.7 | -3.13% ±2.91 | -6.60% |
| 0x6ed82f5fc1a0522c8b937312407597383d757559 | 33 | 31 | 14-13 | -$77 | -1.7% ±32.1 | +0.96% ±3.42 | +0.04% |
| 0x775efa2139f4c4706d56f077f2393b590411e94a | 58 | 31 | 23-6 | +$898 | +13.7% ±22.9 | +0.36% ±1.64 | -0.33% |
| 0xa81aff34f8d19eb7434a655ec6aad2821bedb5a3 | 78 | 30 | 16-14 | -$1,305 | -19.1% ±24.5 | +1.65% ±1.95 | +0.53% |
| 0x8314fd1f002a4e9bbf4b5abb939e24949a4e0f1e | 44 | 28 | 19-9 | +$1,042 | +33.5% ±38.1 | +2.37% ±2.01 | -0.15% |
| 0xec340ed6773dce7fb281ed3238be534b41879bb2 | 40 | 27 | 14-11 | -$841 | -18.5% ±31.7 | -1.98% ±5.49 | -2.92% |
| 0x8bf976b961ce1ea932a62e1f73af87c9e5228292 | 35 | 24 | 17-7 | +$429 | +17.3% ±33.1 | +1.75% ±1.12 | -0.36% |
| 0x74fa9f9ee40f54cdead443ff866d20c54a7bc3e2 | 33 | 22 | 17-5 | +$1,204 | +44.6% ±32.1 | +3.01% ±2.01 | +2.47% |
| 0x684baa57c338c2549aec0aa3f034f695d72a8409 | 24 | 21 | 14-7 | +$181 | +7.8% ±58.8 | +0.73% ±1.33 | -0.11% |
| 0xd70b975d2d2eb3e5f9e7c07ffe2fda8265d9dcb1 | 26 | 21 | 13-8 | +$492 | +17.8% ±38.0 | -1.48% ±3.75 | -4.22% |
| 0xcb2c302227adb2bfd6f295554ebb1599095ef5be | 23 | 20 | 7-6 | -$819 | -12.0% ±27.8 | +5.98% ±9.20 | +4.88% |
| 0x52b7fc8a97df5f18974c06a83909f60c81010aa1 | 22 | 19 | 7-12 | +$41 | +3.1% ±64.1 | +3.36% ±3.77 | +0.12% |

## Bets that lost the most

| Game | Pick | Price | Stake lost | CLV |
| --- | --- | --- | --- | --- |
| lol-big1-vlr-2026-09-27 | BIG | 81c | $500 | -2.0% |
| atp-sanchis-jong-2026-09-28 | Jesper de Jong | 79c | $500 | +0.5% |
| cs2-ksm-boyban-2026-11-10 | KUUSAMO.gg | 49c | $434 | -8.3% |
| lol-g2nord-nbs-2026-09-27 | G2 NORD | 83c | $432 | -2.1% |
| cs2-sinner-thousa-2026-11-06 | Thousand | 49c | $425 | +7.8% |
| lol-anb-sc-2026-09-28 | Skillcamp Esport | 66c | $400 | -4.7% |
| cs2-nicetr-aim1-2026-10-20 | Nice Try | 58c | $391 | +19.1% |
| cs2-mouz-tl1-2026-10-24 | MOUZ | 83c | $390 | +2.8% |
| itf-ono1-land1-2026-11-09 | Luka Bojicic Ono | 83c | $379 | -37.3% |
| dota2-ai1-legion1-2026-10-24 | Astra Invicta | 85c | $376 | +5.1% |
| atp-virtane-pereira-2026-09-28 | Otto Virtanen | 73c | $367 | -1.4% |
| lol-fsk-tos-2026-09-27 | Forsaken | 90c | $352 | +1.3% |

## Sides the rules blocked

Each at a flat $100, had it been bought; the check named is the last one its best bettor failed.

| Rule | Would have filled | W-L | ROI | CLV | CLV, harsh count |
| --- | --- | --- | --- | --- | --- |
| Under 20 bets in the sport and bet type | 6,490 | 3,238-3,197 | -0.5% ±3.0 | +0.30% ±0.34 | -2.26% |
| No CLV there | 2,052 | 1,002-1,042 | -3.4% ±5.1 | -0.53% ±0.49 | -3.03% |
| Both sides in over 10% of markets | 3,166 | 1,440-1,667 | -7.4% ±4.2 | +0.45% ±1.30 | -1.53% |
| Sells early too often | 524 | 247-272 | -1.9% ±9.1 | +0.37% ±0.76 | -2.08% |
| Holds both sides of this game | 536 | 266-259 | -0.4% ±8.0 | -0.52% ±0.69 | -2.66% |
| Under the bettor's usual size | 6,522 | 3,056-3,387 | +1.5% ±3.1 | +0.17% ±0.26 | -2.32% |
| No edge left at the price | 1,002 | 562-431 | +6.4% ±6.7 | +1.87% ±0.52 | +0.57% |
| Price fell over 5% | 598 | 192-389 | -10.6% ±12.1 | +0.88% ±1.39 | -1.96% |
| Stake under $50 | 2,125 | 917-1,203 | +5.9% ±6.4 | +1.82% ±0.41 | -1.57% |
| Strict: copyable CLV not clear of luck | 2,398 | 1,295-1,077 | -1.1% ±4.0 | +0.57% ±0.30 | -1.54% |
| Strict: over 20 bets a day | 1,985 | 1,029-925 | +1.5% ±5.4 | +0.99% ±0.43 | -1.21% |
| Strict: both sides in over 5% of markets | 282 | 126-154 | -17.7% ±12.2 | +0.91% ±0.73 | -1.37% |
| Strict: as many tails against as for | 609 | 351-256 | +10.2% ±8.0 | +1.01% ±0.49 | -0.86% |

## Every change tried on the first 60 days

Gains are against the live rules on the same days. A change went to the test when CLV and ROI were both higher, with 100 or
more filled bets and no lower CLV on the harsh count.

| Change | Filled | CLV | CLV gain | ROI | Profit | To the test |
| --- | --- | --- | --- | --- | --- | --- |
| Live rules | 786 | +1.12% |  | -0.6% | -$696 |  |
| 50 bets needed in the sport and bet type (now 20) | 678 | +1.00% | -0.12 ±0.21 | -0.8% | -$802 | no |
| 100 bets needed there | 551 | +1.05% | -0.07 ±0.46 | +1.5% | +$1,332 | no |
| Shrink CLV with 100 prior bets (now 50) | 754 | +1.23% | +0.12 ±0.28 | -0.3% | -$334 | yes |
| Shrink CLV with 200 prior bets | 710 | +1.27% | +0.15 ±0.33 | +0.8% | +$745 | yes |
| Copyable CLV 1 standard error above zero (now 1.96) | 1090 | +1.34% | +0.23 ±0.42 | -1.1% | -$1,763 | no |
| Copyable CLV 2.5 standard errors above zero | 575 | +1.24% | +0.12 ±0.36 | +3.7% | +$3,337 | yes |
| Copyable CLV 3 standard errors above zero | 480 | +1.44% | +0.33 ±0.55 | +4.0% | +$3,069 | yes |
| Tail test at 2.5 standard errors (now 1.96) | 744 | +1.20% | +0.08 ±0.25 | +0.2% | +$239 | yes |
| Tail test at 3 standard errors | 697 | +1.30% | +0.18 ±0.37 | +2.6% | +$2,598 | yes |
| Both sides in at most 2.5% of markets (now 5%) | 685 | +1.16% | +0.04 ±0.14 | +0.3% | +$304 | yes |
| Early selling at most 5% (now 10%) | 695 | +1.10% | -0.02 ±0.16 | -0.1% | -$96 | no |
| Early selling at most 20% | 868 | +1.08% | -0.04 ±0.11 | -0.5% | -$663 | no |
| At most 10 bets a day (now 20) | 557 | +1.17% | +0.05 ±0.46 | -2.3% | -$2,041 | no |
| At most 50 bets a day | 906 | +1.21% | +0.09 ±0.29 | +0.6% | +$844 | yes |
| No copyable CLV test | 1244 | +1.22% | +0.10 ±0.42 | -0.7% | -$1,215 | no |
| No busy-wallet test | 995 | +1.39% | +0.27 ±0.43 | +0.7% | +$1,004 | yes |
| Both sides limit back to 10% | 903 | +1.04% | -0.08 ±0.18 | -1.1% | -$1,480 | no |
| No more-for-than-against test | 1228 | +1.16% | +0.04 ±0.33 | +1.4% | +$2,495 | no |
| All four strict tests off | 3406 | +0.93% | -0.19 ±0.57 | -0.7% | -$2,908 | no |
| No usual-size test | 845 | +1.15% | +0.03 ±0.13 | +0.4% | +$514 | no |
| Twice the usual size | 322 | +0.90% | -0.22 ±0.78 | +3.3% | +$1,430 | no |
| Two more tails for than against | 249 | +2.03% | +0.91 ±0.85 | -1.3% | -$441 | no |
| At least 2 hours before the start | 673 | +1.16% | +0.04 ±0.15 | +0.3% | +$354 | yes |
| At least 6 hours before | 508 | +1.06% | -0.06 ±0.41 | +1.5% | +$1,184 | no |
| At least 12 hours before | 281 | +0.34% | -0.77 ±0.96 | -2.0% | -$841 | no |
| At most 6 hours before | 499 | +1.45% | +0.34 ±0.58 | -0.7% | -$504 | no |
| At most 12 hours before | 679 | +1.61% | +0.50 ±0.45 | +3.0% | +$3,093 | yes |
| No spreads | 719 | +1.23% | +0.12 ±0.15 | -1.4% | -$1,538 | no |
| No totals | 686 | +1.09% | -0.02 ±0.28 | -3.0% | -$3,273 | no |
| Moneylines only | 586 | +1.14% | +0.03 ±0.35 | -3.9% | -$3,818 | no |
| No soccer | 783 | +1.11% | -0.00 ±0.03 | -0.6% | -$750 | no |
| Esports only | 402 | +1.49% | +0.37 ±0.64 | -5.1% | -$3,215 | no |
| Leave out sports and bet types that lost CLV | 724 | +1.36% | +0.24 ±0.36 | +0.0% | +$24 | yes |
| Prices from 20c to 80c | 728 | +1.24% | +0.12 ±0.14 | -0.0% | -$12 | yes |
| Prices of 70c or less | 656 | +1.32% | +0.21 ±0.22 | +1.1% | +$893 | yes |
| Favourites only | 547 | +0.98% | -0.14 ±0.50 | -1.3% | -$1,309 | no |
| Underdogs only | 262 | +1.44% | +0.32 ±1.02 | +2.3% | +$575 | no |
| Edge of 1% or more (now 0) | 777 | +1.11% | -0.01 ±0.02 | -0.5% | -$563 | no |
| Edge of 2% or more | 718 | +1.10% | -0.02 ±0.14 | +1.1% | +$1,233 | no |
| Edge of 3% or more | 594 | +1.28% | +0.17 ±0.39 | +1.9% | +$1,897 | yes |
| Edge of 5% or more | 344 | +1.95% | +0.83 ±0.76 | +1.1% | +$706 | yes |
| Edge of 10% or less | 774 | +1.21% | +0.09 ±0.14 | +0.9% | +$1,075 | yes |
| No price drop allowed (now 5%) | 266 | +0.65% | -0.46 ±0.88 | -2.2% | -$737 | no |
| Price drop of 1% at most | 305 | +0.35% | -0.77 ±0.85 | -3.9% | -$1,558 | no |
| Price drop of 3% at most | 682 | +1.00% | -0.12 ±0.32 | +1.9% | +$1,916 | no |
| Price drop of 10% at most | 846 | +1.33% | +0.21 ±0.23 | -0.7% | -$969 | no |
| Only when the price has fallen | 681 | +1.19% | +0.07 ±0.22 | +0.7% | +$764 | yes |
| Spread of 2c or less | 778 | +1.09% | -0.03 ±0.03 | -0.2% | -$255 | no |
| A quote under an hour old | 761 | +1.08% | -0.04 ±0.11 | -0.6% | -$662 | no |
| Price not falling over the last hour | 579 | +1.15% | +0.04 ±0.46 | -0.9% | -$788 | no |
| More buying than selling | 588 | +1.42% | +0.30 ±0.39 | -0.9% | -$746 | no |
| Fair price from CLV after 10 minutes | 777 | +1.27% | +0.16 ±0.22 | +1.7% | +$1,873 | yes |
| Fair price halfway to the midpoint | 687 | +1.00% | -0.12 ±0.42 | +0.4% | +$323 | no |
| Confidence of 50 or more | 784 | +1.11% | -0.00 ±0.02 | -0.6% | -$736 | no |
| Confidence of 55 or more | 772 | +1.12% | +0.01 ±0.12 | -0.9% | -$1,097 | no |
| Confidence of 60 or more | 719 | +1.16% | +0.04 ±0.16 | +0.8% | +$896 | yes |
| Flat $100 stakes | 786 | +1.12% | +0.00 ±0.00 | +1.4% | +$1,119 | no |
| An eighth of Kelly (now a quarter) | 538 | +1.09% | -0.03 ±0.53 | +0.1% | +$47 | no |
| Half Kelly | 902 | +1.07% | -0.05 ±0.28 | +1.7% | +$3,493 | no |
| $25 minimum stake (now $50) | 917 | +1.07% | -0.05 ±0.28 | +1.2% | +$1,439 | no |
| $300 a game (now $500) | 774 | +1.13% | +0.01 ±0.04 | -0.5% | -$586 | yes |
| $1,000 a game | 797 | +1.13% | +0.02 ±0.06 | +0.1% | +$119 | yes |
| Buy 1c lower | 513 | +1.48% | +0.37 ±0.42 | +1.2% | +$1,029 | yes |
| Buy 2c lower | 329 | +1.64% | +0.52 ±0.91 | +4.7% | +$2,619 | yes |
| Buy 1c higher | 831 | -0.17% | -1.28 ±0.24 | +0.1% | +$182 | no |
| Cancel after 3 hours | 631 | +1.40% | +0.28 ±0.40 | +0.6% | +$520 | yes |
| Cancel after 6 hours | 705 | +1.37% | +0.25 ±0.33 | -1.2% | -$1,203 | no |
| Cancel 30 minutes before the start | 705 | +1.26% | +0.14 ±0.28 | -0.7% | -$789 | no |
| Cancel 60 minutes before the start | 665 | +1.31% | +0.20 ±0.30 | -0.4% | -$369 | yes |
| 3 bets a day behind one bettor | 654 | +1.11% | -0.00 ±0.27 | -3.1% | -$3,057 | no |
| Scans to noon only | 475 | +1.06% | -0.06 ±0.50 | +2.4% | +$1,786 | no |
| Scans from noon only | 572 | +1.20% | +0.08 ±0.49 | -1.1% | -$933 | no |
| No scans after 5 PM | 635 | +1.15% | +0.03 ±0.31 | +0.2% | +$219 | yes |

## The test on the last 30 days

| Change | Filled | CLV | CLV gain | ROI | ROI gain | CLV gain, every wallet | Kept |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Live rules | 311 | +0.99% |  | +3.7% |  |  |  |
| Shrink CLV with 100 prior bets (now 50) | 290 | +1.01% | +0.02 ±0.14 | +3.7% | -0.1 | -0.06 | no |
| Shrink CLV with 200 prior bets | 274 | +1.05% | +0.06 ±0.28 | +3.6% | -0.2 | -0.03 | no |
| Copyable CLV 2.5 standard errors above zero | 227 | +1.60% | +0.61 ±0.52 | +5.0% | +1.3 | +0.07 | yes |
| Copyable CLV 3 standard errors above zero | 167 | +1.33% | +0.35 ±0.70 | -0.1% | -3.8 | -0.31 | no |
| Tail test at 2.5 standard errors (now 1.96) | 280 | +1.29% | +0.30 ±0.44 | +5.0% | +1.3 | +0.28 | no |
| Tail test at 3 standard errors | 239 | +0.91% | -0.08 ±0.57 | +1.1% | -2.6 | +0.17 | no |
| Both sides in at most 2.5% of markets (now 5%) | 286 | +1.34% | +0.35 ±0.32 | +2.0% | -1.7 | +0.61 | no |
| At most 50 bets a day | 629 | +1.50% | +0.51 ±0.74 | +6.5% | +2.7 | +0.19 | no |
| No busy-wallet test | 848 | +1.29% | +0.30 ±0.73 | +6.3% | +2.5 | +0.14 | no |
| At least 2 hours before the start | 249 | +1.02% | +0.03 ±0.27 | +8.0% | +4.2 | +0.01 | no |
| At most 12 hours before | 304 | +1.04% | +0.05 ±0.36 | +5.6% | +1.9 | -0.07 | no |
| Leave out sports and bet types that lost CLV | 299 | +1.10% | +0.12 ±0.22 | +3.4% | -0.3 | +0.47 | no |
| Prices from 20c to 80c | 290 | +1.03% | +0.04 ±0.10 | +3.8% | +0.1 | +0.11 | no |
| Prices of 70c or less | 250 | +1.24% | +0.26 ±0.26 | +3.3% | -0.4 | +0.23 | no |
| Edge of 3% or more | 183 | +1.18% | +0.20 ±0.54 | +7.5% | +3.7 | -0.13 | no |
| Edge of 5% or more | 82 | +0.82% | -0.17 ±1.54 | +3.4% | -0.4 | +0.27 | no |
| Edge of 10% or less | 313 | +0.94% | -0.05 ±0.10 | +4.3% | +0.6 | -0.05 | no |
| Only when the price has fallen | 278 | +1.05% | +0.06 ±0.19 | +6.4% | +2.6 | +0.22 | no |
| Fair price from CLV after 10 minutes | 329 | +1.08% | +0.09 ±0.19 | +4.0% | +0.3 | -0.03 | no |
| Confidence of 60 or more | 278 | +1.10% | +0.11 ±0.19 | +6.3% | +2.6 | +0.00 | no |
| $300 a game (now $500) | 306 | +1.02% | +0.03 ±0.07 | +3.9% | +0.2 | +0.01 | no |
| $1,000 a game | 319 | +0.94% | -0.05 ±0.07 | +3.8% | +0.0 | -0.02 | no |
| Buy 1c lower | 172 | +0.95% | -0.04 ±0.65 | +8.0% | +4.2 | -0.43 | no |
| Buy 2c lower | 122 | +1.56% | +0.58 ±1.04 | +3.0% | -0.7 | -0.04 | no |
| Cancel after 3 hours | 250 | +1.19% | +0.21 ±0.40 | +3.7% | -0.1 | +0.60 | no |
| Cancel 60 minutes before the start | 247 | +1.02% | +0.03 ±0.25 | +5.0% | +1.3 | +0.17 | no |
| No scans after 5 PM | 240 | +1.00% | +0.01 ±0.46 | +4.2% | +0.4 | -0.23 | no |
| Best 2 together | 244 | +1.24% | +0.25 ±0.45 | +6.9% | +3.1 | +0.18 | no |
| Best 3 together | 129 | +1.28% | +0.29 ±1.02 | +11.7% | +8.0 | +0.20 | no |
| Best 4 together | 115 | +1.70% | +0.71 ±1.13 | +6.6% | +2.9 | +0.51 | no |
| Best 5 together | 92 | +1.77% | +0.78 ±1.43 | +13.5% | +9.8 | +0.49 | no |
| Best 6 together | 83 | +1.83% | +0.84 ±1.56 | +14.9% | +11.1 | +0.56 | no |
| Best 7 together | 82 | +1.91% | +0.92 ±1.57 | +16.3% | +12.5 | +1.00 | no |
