"""The NBA's injury reports over a span of days, for replays of the news rule (sbmodel/nbanews.py): every report on the
hour and half hour, as the rows its reader returns. Writes out/nba_reports-<shard>.json.gz: {"2026-12-01T17:30": rows, or
null if the league posted none then}. Reads the league's public files only."""
from __future__ import annotations

import argparse
import gzip
import json
import os
import time
from datetime import datetime, timedelta

from sbmodel import nbanews

from .common import OUT, emit

FIRST = datetime.fromisoformat(os.environ.get("NBA_FROM", "2026-10-01"))
LAST = datetime.fromisoformat(os.environ.get("NBA_TO", "2026-12-25"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shard", type=int, default=0)
    ap.add_argument("--of", type=int, default=1)
    a = ap.parse_args()
    marks = []
    t = FIRST
    while t < LAST:
        marks.append(t)
        t += timedelta(minutes=30)
    got, errors = {}, 0
    for m in marks[a.shard::a.of]:
        try:
            got[m.isoformat(timespec="minutes")] = nbanews.fetch(m)
        except Exception as e:      # left out, so a replay can tell it from a time with no report
            errors += 1
            if errors <= 5:
                emit("NBA_ERROR", {"mark": str(m), "error": f"{type(e).__name__}: {e}"[:300]})
        time.sleep(0.2)
    OUT.mkdir(parents=True, exist_ok=True)
    with gzip.open(OUT / f"nba_reports-{a.shard}.json.gz", "wt") as f:
        json.dump(got, f, default=str)
    emit("NBA_DONE", {"asked": len(marks[a.shard::a.of]), "found": sum(v is not None for v in got.values()),
                      "errors": errors})


if __name__ == "__main__":
    main()
