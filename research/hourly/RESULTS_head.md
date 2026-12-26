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

