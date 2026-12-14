# Walk-forward backtest of the wallet model

Read-only research behind the live model's settings (Dec 2026). Nothing here writes to the database.

## How it works

- `extract.py` dumps the picks, tokens, markets, wallets and the latest scores (read-only session), and
  `prices.py` backfills every started market's price history from Polymarket (5-minute buckets where Polymarket
  still keeps them, about 60 days, hourly before that), in 6 shards. Both run in GitHub Actions
  (`.github/workflows/backtest.yml`, by hand, on a branch) because Polymarket isn't reachable from every
  machine; the outputs land in `research/data/` (not kept on main: about 50 MB).
- `wf.py` re-runs the live scoring (`sbmodel/scoring.py`) as of each nightly run, 10:00 UTC every day from 12 Sep
  to 10 Dec 2026, from the bets settled before it. With the database's own CLV and the live lifetime numbers it
  reproduces the live `scores` table exactly.
- `card.py` re-runs the card (`dash.best_bets`) at each run: positions held before the run in games 30 minutes to
  36 hours out, bought at the run's mid plus an assumed half spread (1¢; 2¢ college basketball; 3¢ esports maps
  and both-teams-to-score) plus the taker fee; settled against the result and the last price before the start.

## The studies

| Module | Question | Result file |
| --- | --- | --- |
| `report1.py` | Ask 1: the confidence-50 card over 90 days, by band and sport; days 1–60 vs 61–90 persistence | `results/ask1.json` |
| `signal.py` | Is there a copyable signal on every side the card scored, not only the picks? | `results/signal.json` |
| `persistence_blend.py` | Ask 1, wallet level: the CLV/results weight that best predicts next-30-day CLV | `results/persistence_blend.json` |
| `clv_weight_check.py` | The signal check at CLV weights 0.6, 0.9 and 1.0 (unpaired) | `results/clv_weight_check.json` |
| `paired.py` | Each model change against the one before it, on the same games, over all 90 days | `results/paired_checks.json` |
| `pricecheck.py` | Ask 3: the price check's push size and margin, and the calibration table | `results/ask3.json` |
| `ask4.py` | Ask 4: five rating changes, one at a time | `results/ask4_paired.json` |
| `ask5.py` | Is the push too big? The push re-fit walk-forward to the close and to the bets' CLV, the bet-rule table at each, and the Kelly sizing each supports | `results/ask5.json` |
| `ask6.py` | What to add or remove to turn the live rule's replay ROI positive: segments, 15 remove rules fixed in advance, a sport cut judged out of sample, other margins, push 0.5, a fade veto, the bets at the bid, and re-walked wallet variants (light tails, conviction, best 10/15/20/30 tails) | `results/ask6.json` |

`results/ask4_split90_days61_90.json`, `results/ask3_split60_one_rating.json` and `results/ask3_with_fades.json`
are earlier passes, kept for the record; the module docstrings say what superseded them.

## Run it

```
# research/data/ filled by the backtest workflow (or copied from a run's artifacts)
pip install -r requirements.txt pandas pyarrow
python -m research.report1      # ~15 min
python -m research.paired       # walks are cached in research/cache/ (~2 min each)
python -m research.pricecheck
python -m research.ask4
python -m research.ask5         # reads the cached walk-forward cards
python -m research.ask6         # reads the cached cards; walks the wallet variants on first use (~5 min each)
```

## Caveats

- Survivorship: wallets removed by cleanup lost their picks, so the 90 days only hold wallets still tracked.
- A position's stake and average price are its final ones, so one still being built after a run is overstated
  (checked: counting only positions complete before the run keeps the line-move result).
- There is no order-book history, so the spread is assumed; the live fill check reads the real book. The book
  recorder (supabase/functions/book-recorder) keeps it from 11 Dec on.
- The replay's `clv_ask` is the close less the ask, before the taker fee; `ask5.py` reports both.
- The fair price is the Polymarket mid: the project has no sportsbook feed for a no-vig line.
- Polymarket's lifetime numbers are today's, so the lifetime starting rating can't be replayed without
  look-ahead; the "adjusted" mode removes the tracked bets settled after each run, not the untracked ones.
- 12 Sep to mid-Oct uses hourly prices, so CLV there is coarser.
