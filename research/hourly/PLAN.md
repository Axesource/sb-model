# The 90-day hourly backtest: the plan (Dec 25, written before any change was tested)

*Changed after it was written, before any change was tested: Hasan added a 9:50 PM scan to the live schedule, so the replay
has 15 scans a day, 7:50 AM to 9:50 PM. `RESULTS.md` has the outcome.*

Hasan, Dec 25: backtest tracked wallets' bets over the last 90 days with a scan every hour of the day, then improve the
model with what it shows.

**Window.** Scans on Sep 26 to Dec 24, Toronto time. The first 60 days (to Nov 24) find changes. The last 30 (Nov 25 to
Dec 24) test them. The last 30 are not unseen: the 100-idea study (`research/hundred`) judged its ideas on Nov 1 to
Dec 13, and the strict rule that is live came out of it. Nothing here can undo that.

**Scans.** 7:50 AM to 8:50 PM, every hour (14 a day), as the live schedule will be; on the hour (8 AM to 9 PM) as a check;
and the 13 scans that ran until today.

**Known at a scan.** Trades up to the scan; wallets graded once a day at 8:41 AM (used 35 minutes later) on games that
started 6 hours or more before; the best bid 4 minutes after the scan, read from the resting orders that traded.

**A bet.** The live rules with the live settings: strict rule on, 6-hour test off, quarter Kelly on $10,000, $50 minimum,
$500 a game counting unfilled buys, a side bet once. Filled if a trade at our price or lower comes before the start. A
second, harsher count needs a trade below our price, because others may be ahead of us in line. Makers pay no fee.

**Two sets of wallets.** The ones tracked now, as asked. Many were added in December because they had done well in this
same window, so the same rules also run on every wallet on Polymarket, where nobody was picked with hindsight.

**A change goes from the first 60 days to the test** if, on tracked wallets, both CLV and ROI beat the live rules' there,
with 100 or more filled bets, and CLV under the harsher fill isn't lower.

**A change is kept** if, on the last 30 days: CLV and ROI are both higher; it has 100 or more filled bets; the CLV gain is
larger than its 95% error (errors by game; ROI is too noisy to ask that of it); and CLV is also higher on all wallets.

**Changes to try**, one at a time, then the ones that pass the first 60 days together:

1. Bettor's record: 50 or 100 bets in the cell (now 20); prior 100 or 200 (now 50); copyable CLV at 1, 2.5 or 3 errors
   (now 1.96); tail test at 2.5 or 3 errors (now 1.96).
2. Habits: both sides at most 2.5% (now 5%); selling early at most 5% or 20% (now 10%); 10 or 50 bets a day (now 20).
3. Each strict test off by itself, and all of them off.
4. Size: no usual-size test; twice the usual size.
5. Net tails 2 (now 1).
6. Time: at least 2, 6 or 12 hours before the start; at most 6 or 12.
7. Markets: no spreads; no totals; moneylines only; no soccer; esports only; leave out the sport and bet type cells that
   lost CLV in the first 60 days.
8. Prices: 20c to 80c; 70c or less; favourites only; underdogs only.
9. Edge at least 1, 2, 3 or 5%; at most 10%. Drop at most 0, 1 or 3% (now 5), or 10%. Only when the price has fallen; only
   when it hasn't.
10. The market: spread at most 2c; a quote under an hour old; price not falling over the last hour; more buying than selling.
11. Our order: one or two cents lower; one cent higher; cancelled after 3 or 6 hours, or 30 or 60 minutes before the start.
12. Fair price from the bettor's CLV after 10 minutes; halfway to the market's midpoint.
13. Confidence at least 50, 55 or 60 (now none).
14. Stake: flat $100; an eighth or half Kelly; $25 minimum; $300 or $1,000 a game.
15. At most 3 bets a day behind one bettor.
16. Scan hours: mornings only (to noon), afternoons and evenings only, no scans after 5 PM.
