#!/bin/sh
# The 90-day hourly backtest, start to finish. Needs, in one folder ($TAPE), every fills-*, pfills-* and catalogue.csv.gz of
# the repository's "tape" release; the tracked wallets as CSVs ($TRACKED_CSV, comma separated); and the past NBA injury
# reports in $WORK/nba (job.txt "nba_reports 12" on a branch other than main writes them to research/data).
#   TAPE=... TRACKED_CSV=... WORK=/path/to/scratch sh research/hourly/run.sh
# About 11 GB of memory. The PLAN.md rules for keeping a change are in r2.py (first 60 days) and r4.py (last 30).
set -e
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$WORK/tmp"
cd "$WORK"
python "$here/p01.py" fills pq
python "$here/p01.py" pfills ppq
python "$here/p02.py"
python "$here/p03.py"
for s in hourly onhour old13; do
    python "$here/p04.py" $s d_$s.parquet
    python "$here/p05.py" d_$s.parquet c_$s.parquet
done
for r in r3 r2 r5 r4 sched diag; do python "$here/$r.py" > $r.txt; done
python "$here/p04.py" now18 d_now18.parquet && python "$here/fewer.py" > fewer.txt     # the seven scans of Dec 30
python "$here/write_results.py" tables.md     # RESULTS.md is RESULTS_head.md and these
