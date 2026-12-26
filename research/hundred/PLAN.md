# 100 improvements: the plan, written before any of them was tested (Dec 25)

Hasan, Dec 25: "Think of 100 things we can do to improve the model and then execute on each thing one by one."

**Data.** The sports tape (`research/tape.py`): every pre-game Polymarket sports fill, Apr 28 to Dec 13. No wallet is
missing because the tracker hadn't found it or had dropped it.

**Replay.** Each Monday the tails are picked from the 90 days before it. A tail's bet is a signal once its stake reaches
its usual size. We decide 30 minutes later (the scans are hourly), at the best bid then, read from the resting orders
that traded. The buy fills only if someone later sells *below* our price before the start (being next in line at our price
is not counted as a fill). CLV is the close less our price, in cents a share.

**Guard against luck.** 100 ideas on one history will make some look good by chance, so:
1. games Jul 13 to Oct 31 choose each idea's setting ("tuning"); games Nov 1 to Dec 13 judge it once ("check");
2. errors are clustered by game, since bets on one game win and lose together;
3. an idea HOLDS UP if it beats the current rule in both periods and its check result survives a 10% false-discovery
   correction over every replayed idea. HINT: right direction in both, not significant. Otherwise NO.

## A. Which bettors to follow
1. Find tails among every wallet on the tape, not only the ones the tracker follows
2. Luck bar: 1.0, 1.96 (now), 2.5, 3, 4 standard errors
3. Look back 30, 60, 90 (now) or 180 days
4. Weight recent bets more (30-day half-life)
5. Overall bets needed: 50 (now), 100, 200, 400
6. Bets needed in the sport and bet type: 20 (now), 50, 100, 200
7. Prior that shrinks a bettor's CLV: 50 (now), 100, 200, 500 bets
8. Shrink a thin sport record toward the bettor's overall CLV, not toward zero
9. Set the fair price from copyable (10-minute lagged) CLV, not CLV at the bettor's own entry
10. Use a trimmed mean CLV, so a few huge moves don't make a record
11. Require the sport and bet type record itself to clear luck
12. Drop the "must be up money" test
13. Leave out bettors who mostly rest orders (their CLV is the spread, which we can't copy)
14. Weight a bettor's CLV by stake
15. Both-sides habit limit: none, 20%, 10% (now), 5%
16. Early-selling habit limit: none, 20%, 10% (now), 5%
17. Pick tails with a false-discovery correction over all wallets
18. Require a positive CLV in both halves of the look-back
19. Follow only big bettors: usual stake $100+, $500+, $1,000+
20. Leave out very busy wallets (likely bots): over 20, 50 bets a day

## B. Which of their bets to copy
21. Require 2+ or 3+ tails on the side
22. Skip a side when a tail holds the other
23. Require more tails for than against
24. Conviction: stake at least 1x (now), 2x, 5x their usual
25. Drop the usual-size check
26. Bet against proven losers (fades)
27. Skip a side fades hold
28. Count wallets that copy each other as one
29. Copy only bets the tail paid the ask for
30. Bettor's price range: skip under 20c, over 80c
31. Favourites only, or underdogs only
32. Cut sports by their tuning-period result
33. Leave out spreads
34. Leave out totals
35. Esports only
36. Leave out soccer
37. Leave out college sports
38. Bets placed at most 2, 6, 12 hours before the start
39. Bets placed at least 6, 12, 24 hours before the start
40. Main moneylines only

## C. Price, timing and fills
41. React in 1, 5, 15, 30 (now), 60, 180 minutes
42. Take the ask instead of resting
43. Rest one tick above the bid
44. Rest one tick below the bid
45. Rest at the bettor's own entry price
46. Cancel an unfilled buy after 1, 3, 6 hours
47. Cancel unfilled buys 15, 30, 60 minutes before the start
48. Price drop allowed below the bettor's entry: 0%, 1%, 3%, 5% (now), 10%
49. Bet only when the price hasn't fallen at all since they bought
50. Skip when the price has already run above their entry
51. Skip wide spreads (over 2c, 3c)
52. Trade only wide spreads (a resting buy earns more there)
53. Need volume in the market before betting ($1k, $10k, $50k)
54. Leave out the busiest markets
55. Take the ask only in fee-free and low-fee markets
56. Rest first, take the ask near the start if unfilled
57. Cancel when the bid falls below our price's level by 2c
58. Require recent trading (a quote under an hour old)
59. Fill test: traded at our price (now) or through it
60. Join only when the last trade was a buy

## D. Edge and stake
61. Minimum edge 0% (now), 1%, 2%, 3%, 5%
62. Maximum edge: treat a huge edge as a warning
63. Fair price anchored on the market's midpoint, not the bettor's entry
64. Fair price as a fitted blend of the bettor's entry and the midpoint
65. Confidence minimum 0 (now), 50, 60, 70
66. Quarter and half Kelly instead of full
67. Flat stakes
68. Cap per game $100, $300, $500 (now)
69. Cap per bettor per day
70. Cap total money at risk per day
71. Skip prices of 80c+, where full Kelly stakes are largest
72. Stake from the expected CLV after a fill, not the raw edge

## E. A learned model
73. Ridge regression of CLV on every signal feature, walk-forward
74. Gradient-boosted trees on the same features
75. Model the chance of a fill, and bet on fill x CLV
76. Model CLV given a fill (what adverse selection costs)
77. Add the market's own momentum over the last hour
78. Add order-flow imbalance (buys less sells) before the bet
79. Add the bettor's price against the market when they bought
80. Consensus: sum every tail's evidence on both sides
81. Closing-price calibration: are favourites or underdogs mispriced at the close?
82. Learned model on all wallets' flow, not only the tails'
83. Take the ask only where the learned model beats the ask plus fee
84. Bet the top 5%, 10%, 20% of the model's scores

## F. Live pipeline and record
85. Check the live database is closed to outsiders
86. Re-check every resting buy each scan, and cancel ones that no longer have an edge
87. Cancel a resting buy when its bettor sells out
88. Cancel a resting buy when a tail buys the other side
89. Extend the news cancel beyond the NBA with a price-drop cancel
90. Record the stricter fill test beside the current one
91. Record the midpoint at the decision, so CLV can be split into spread and signal
92. Record how long after the bettor's buy we decided
93. Stop one bettor's bets piling up (three overs from one bettor in one day)
94. Compare the filled and the unfilled bets' CLV on the results page's data
95. Error bars clustered by game on the record
96. A stop rule: how many bets until the record can tell profit from luck
97. A go-live test on the lower end of CLV, not its average
98. Log a challenger rule beside the live one
99. Test that the live check and the replay decide the same way
100. One command that re-runs all of this on new data
