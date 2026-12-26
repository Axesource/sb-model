# Our own price for every market: the plan (Dec 26, written before any game from Nov 1 on was looked at)

Hasan, Dec 26: "can you find ways to improve the model, use as much usage as needed and as much time as needed."

173 changes to the live rule have been tried on overlapping dates. This study looks for something new instead: a price of
our own for every market, from four signals the model doesn't use, and better ways to buy on it.

**Data.** The sports tape (every pre-game fill, Apr 28 to Dec 24). A market is looked at every 10 minutes in the last 48
hours before its start, if it or another market of its game traded in the 10 minutes before, and $300 has been bet on it.
Its price is the last trade at the bid and at the ask.

**The call.** How far, in cents, the midpoint should move by the start. Boosted trees on the four signals and the market's
own trading, fitted on games that had started, refitted every two weeks, used only on later ones.

1. **Every bettor's flow.** What all wallets have bought, each weighted by its copyable CLV over the 90 days before that
   week (shrunk with 180 bets), over 10 minutes, 1 hour, 6 hours and since the start, in this market and in the game's others.
2. **Joint weights.** One weight for every wallet, all fitted together (ridge, strength 1,000), so a wallet that follows
   others gets no credit for them. Refitted every two weeks.
3. **The game's other markets.** The price the rest of the game's markets imply: moneyline, spreads and totals through one
   expected margin and one expected total; a series' moneyline, map handicaps, map totals and map winners through one chance
   per map; soccer's three prices adding to 1.
4. **Ratings.** Each team's or player's strength from the closing prices of its past games (ridge, 60-day half-life).

**The close** is the last quoted midpoint, not the average price of the last 15 minutes the earlier studies used. On older
games results follow the midpoint (its slope on the difference is 0.97 ±0.19), and the average flatters a resting buy by 0.3 to 0.6 cents,
because a price that has just fallen through our buy hasn't fallen through the average yet.

**Games.** To Oct 31: everything was built and chosen on these (Sep 7 to Oct 31 is out of the learner's sample). Nov 1 to
Dec 24: looked at once, after this file. The earlier studies used the same dates for other ideas, and nobody has looked at
these signals on them.

## What the older games showed (so what is already known)

| Sep 7 to Oct 31, cents a share | Fills | First in line | Last in line |
| --- | --- | --- | --- |
| The live rule (2.5 errors) on every tail, left until the start | 992 / 666 | +0.16 ±0.21 | -0.92 ±0.29 |
| Call of 1c or more, at the 18 scans, until the next scan | 3,029 / 1,144 | +1.01 ±0.11 | -0.22 ±0.24 |
| Call of 1c or more, every 10 minutes | 6,632 / 2,541 | +1.02 ±0.08 | +0.10 ±0.17 |
| Live rule's bets with a call of 1c or more | 124 / 82 | +1.37 ±0.52 | +0.34 ±0.73 |
| Live rule's bets with the call against them | 193 / 118 | -0.20 ±0.35 | -1.75 ±0.47 |

First in line: filled once anyone sells at our price. Last in line: only when a trade goes below it. What real resting
buyers got while the call on their side was 1c or more, by dollars (at most $500 a side): +0.56 ±0.10; with the call 1c or
more against them: -0.5 to -0.7.

Taking the ask where the call beats the ask and the fee by 0.5c: +0.90 ±0.32 at prices somebody really paid.

## The ideas, and how each is judged on Nov 1 to Dec 24

| # | Idea | Judged by | Holds up if |
| --- | --- | --- | --- |
| 1-4 | Each signal above | squared error of the call with it, less without it | smaller with it, by 2 standard errors |
| 5 | Buy any side with a call of 1c or more at the scans, until the next scan, instead of the live rule's bets | close less price, first and last in line; what real resting buyers got | both above the live rule's on the same weeks by 2 standard errors, and the real buyers' above 0 by 2 |
| 6 | The same every 10 minutes | the same | last in line above idea 5's, in both periods |
| 7 | Keep only the live rule's bets with a call of 1c or more | the same, kept against dropped | kept above dropped by 2 standard errors, first in line |
| 8 | Drop the live rule's bets the call is against (below 0) | dropped against kept | dropped below kept by 2 standard errors, first in line |
| 9 | Bid one cent over the best bid when the gap is 2c or more | real quotes only (the live system logged 13,000, from Dec 11): our price is then surely the best | above 0 by 2 standard errors with a call of 1c or more |
| 10 | Take the ask where the call beats the ask and the fee by 0.5c | prices somebody really paid in the next 10 minutes | above 0 by 2 standard errors |
| 11 | NFL and NBA totals: add 0.17 x how far the day's other totals have moved toward the over in 3 hours | move to the close after the call, slope | slope above 0 by 2 standard errors |
| 12 | A second learner for what a filled buy is worth, averaged with the call by rank | first and last in line, the best 50,000 snapshot sides | both above the call alone |

Errors are by game. With 12 ideas, one or two would pass by luck at 2 standard errors, so anything that passes is then
attacked: by month, by sport, on fresh prices only, on the live system's real quotes, with the call's sign shuffled between
games, and on the wallets and games the learner never saw.

**What decides a change.** Nothing here changes the live rule. What holds up is built to log beside it, and Hasan decides.
