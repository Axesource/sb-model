"""The first part of the forecast's trade history (sbmodel/forecast_store.py), from the sports tape (research/tape.py): every
order filled on the chain before the start of a scored market's game, June 28 to December 25, 2026. It ran once:

    python -m research.calls.seed [--tape DIR] [--out DIR]      (research/job.txt "calls.seed")

Without --out the files go to the repository's `forecast` release, which is made if it isn't there; a release that already has a
part is left alone. The later parts come from the public trades feed. About 4 GB of tape and 8 GB of memory.
"""
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

from sbmodel import forecast_store as S
from sbmodel.release import Release

from ..common import emit

FROM, END = 1782600000, 1798200000        # the games' starts: from June 27, 23:00 UTC, before December 25, 12:00
SINCE = 1781000000                        # no trade before June 9


def build(tape: Path, out: Path) -> list[Path]:
    import duckdb
    t0, con = time.time(), duckdb.connect()
    con.execute(f"SET threads={os.cpu_count() or 4}; SET memory_limit='8GB'; SET preserve_insertion_order=false; SET temp_directory='{out}/tmp'")
    con.execute(f"""CREATE TABLE tokens AS SELECT tid::int tid, condition_id cond, outcome_index::tinyint oi, outcome, sport, market_type mt,
                           try_cast(line AS double) line, gs::bigint gs, regexp_replace(event_slug, '-more-markets$', '') ev, try_cast(payout AS double) payout
                    FROM read_csv('{tape}/catalogue.csv.gz', header=true, quote='"', escape='"', all_varchar=true)
                    WHERE try_cast(gs AS bigint) >= {FROM} AND gs::bigint < {END}""")
    # Of a game's three Yes/No prices, the catalogue lists the home side first, then the draw, then the away side.
    con.execute("""CREATE TABLE markets AS WITH m AS (
                       SELECT cond, any_value(ev) ev, any_value(sport) sport, any_value(mt) mt, any_value(line) line, max(outcome) FILTER (WHERE oi = 0) o0,
                              max(outcome) FILTER (WHERE oi = 1) o1, any_value(gs) gs, max(payout) FILTER (WHERE oi = 0) pay0, min(tid) tid
                       FROM tokens GROUP BY cond)
                   SELECT (row_number() OVER (ORDER BY cond))::int mid, cond, ev, sport, mt, line, o0, o1,
                          (CASE WHEN mt = 'moneyline' AND o0 = 'Yes' AND count(*) FILTER (WHERE mt = 'moneyline' AND o0 = 'Yes') OVER (PARTITION BY ev) = 3
                                THEN row_number() OVER (PARTITION BY ev, mt = 'moneyline' AND o0 = 'Yes' ORDER BY tid) - 1 END)::int leg, gs, pay0
                   FROM m""")
    files = sorted(str(p) for p in [*tape.glob("fills-*"), *tape.glob("pfills-*")])
    # One log is one order filled; the two readers of the tape overlap by a few blocks.
    con.execute(f"""CREATE TABLE fills AS SELECT DISTINCT ON (seq) f.block * 1000000 + f.log_index seq, f.ts, f.wallet, f.role = 't' tk, f.side = 'B' buy, k.cond, k.oi,
                           (f.usdc / f.shares)::float px, f.usdc::float usd
                    FROM read_csv({files}, header=true, columns={{'ts': 'BIGINT', 'block': 'BIGINT', 'log_index': 'BIGINT', 'ex': 'VARCHAR', 'wallet': 'VARCHAR',
                                  'role': 'VARCHAR', 'side': 'VARCHAR', 'tid': 'BIGINT', 'usdc': 'DOUBLE', 'shares': 'DOUBLE', 'fee': 'DOUBLE'}}) f
                    JOIN tokens k USING (tid)
                    WHERE f.shares > 0 AND f.ts < k.gs AND f.ts >= {SINCE} AND f.usdc / f.shares BETWEEN .001 AND .9995""")
    con.execute("DELETE FROM markets WHERE cond NOT IN (SELECT DISTINCT cond FROM fills)")       # over half of the catalogue never traded
    emit("SEED", {"files": len(files), "fills": con.execute("SELECT count(*) FROM fills").fetchone()[0], "seconds": round(time.time() - t0)})
    con.execute("CREATE TABLE wallets AS SELECT (row_number() OVER (ORDER BY wallet))::int w, wallet FROM (SELECT DISTINCT wallet FROM fills)")
    done = [S.write(con, "wallets", out / f"wallets-{END}.parquet", "w")]
    for (month,) in con.execute("SELECT DISTINCT strftime(to_timestamp(gs), '%m') FROM markets ORDER BY 1").fetchall():
        con.execute(f"""CREATE OR REPLACE VIEW trades AS SELECT m.mid, f.seq, f.ts::int ts, w.w, f.tk, f.buy, f.oi, f.px, f.usd
                        FROM fills f JOIN markets m USING (cond) JOIN wallets w USING (wallet) WHERE strftime(to_timestamp(m.gs), '%m') = '{month}'""")
        done.append(S.write(con, "trades", out / f"trades-{END}-{month}.parquet", "mid, seq"))
    done.append(S.write(con, "markets", out / f"markets-{END}.parquet", "mid"))
    emit("SEEDED", {p.name: p.stat().st_size for p in done} | {"seconds": round(time.time() - t0)})
    return done


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tape", default="tape")
    ap.add_argument("--out")
    ap.add_argument("--shard", type=int, default=0)       # the research workflow gives every module these two
    ap.add_argument("--of", type=int, default=1)
    a = ap.parse_args()
    tape, out = Path(a.tape), Path(a.out or "forecast-store")
    out.mkdir(parents=True, exist_ok=True)
    release = None if a.out else Release(S.TAG, S.TITLE, S.BODY)
    if release and S.ends(release.assets()):
        raise SystemExit("the forecast release has a part already")
    if not tape.exists():
        source = Release("tape")
        for name, asset in source.assets().items():
            if name.startswith(("fills-", "pfills-", "catalogue")):
                source.download(asset, tape / name)
    for path in build(tape, out):
        if release:
            release.upload(path, replace=False)


if __name__ == "__main__":
    main()
