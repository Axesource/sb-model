# 100 improvements: the results (Dec 25)

`PLAN.md` has the data, the replay and the rule for judging, all written before any idea was tested. This file is written
by `write_results.py` from `results/*.json`.

**In one paragraph.** The bettors' picks do beat the closing price, by about 1.2 cents a share over every side. A resting
buy gives that back, because it fills most often when the price is on its way down. The current rules come out between
-0.5 cents a share (a fill needs a trade below our price) and +0.4 (a trade at our price is enough) on the games from
Nov 1 to Dec 13. Five tests together, the strict rule (`sbmodel/strict.py`), move that to between 0.0 and +0.9 on about a
sixth as many bets. That is roughly break-even at worst and a small edge at best. It is not proof of profit.

| Nov 1 to Dec 13, cents a share | Bets a week | Trade below our price | Trade at our price | Return at our price |
| --- | --- | --- | --- | --- |
| Current rules | 1,096 | -0.51 ±0.07 | +0.44 ±0.05 | +1.7% ±1.5 |
| Strict rule | 173 | +0.01 ±0.25 | +0.88 ±0.20 | +3.7% ±4.0 |
| Strict rule, buys expire an hour before the start | 173 | +0.17 ±0.27 | +0.98 ±0.20 | +3.3% ±4.1 |

Those are over every wallet on Polymarket. On the wallets the tracker follows, 55 bets a week: -0.54 ±0.48 and
+0.72 ±0.36. The ± is one standard error, by game.

**Read these with care.** The five tests were chosen together on the games to Oct 31, but each had already been seen on
its own on the later games, so the later result flatters the rule a little. Only bets from now on are a clean test.
On the 26 filled and priced live bets so far, the 7 the strict rule would keep averaged +3.3% CLV and the 19 it would drop
-1.9% (this check left out the tails-on-each-side test). Both groups have lost money, and the sample is too small to lean
on.

**Verdicts.** HELPED: better than the current rules in both periods, and clear of luck in the second after correcting for
the number of ideas. MAYBE: better in both, not clear of luck. NO: not better in both. UNCLEAR: couldn't be judged on this
data. LEARNED: a measurement, not a change. BUILT: a change to the live pipeline or the record. The gain is in cents a
share, on fills that need a trade below our price, at the setting that did best in tuning.
