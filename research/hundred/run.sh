#!/bin/sh
# The 100-idea study, start to finish (idea 100). Needs the raw tape (research/tape.py; the repository's "tape" release)
# in $TAPE and, for the "only tracked wallets" rows, a CSV of tracked wallets in $TRACKED_CSV. About 25 minutes, 11 GB
# of memory and 15 GB of disk. Works in $WORK and leaves the result files there.
#   TAPE=/path/to/raw TRACKED_CSV=/path/to/tracked.csv WORK=/path/to/scratch sh research/hundred/run.sh
# FROM=s04_records starts at that step, with what the steps before it left in $WORK.
set -e
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$WORK/pq" "$WORK/tmp"
cd "$WORK"
for step in s01_tape s02_fees s03_prices s04_records s05_signals s06_bids s07_baseline \
            t01_bettors t02_which_bets t03_price_timing s08_learned_data t04_edge_stake t05_learned t05_learned_fresh \
            t05_ask_check t06_fresh_quotes t07_pipeline verdicts t08_combined t09_parity; do
    if [ -n "$FROM" ] && [ "$step" != "$FROM" ]; then continue; fi
    FROM=
    echo "== $step"
    python "$here/$step.py"
done
