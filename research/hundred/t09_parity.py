"""Idea 99: the live strict tests (sbmodel/rules.stats_of, strict.check) against the replay's, on the same bets."""

import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[2]))
import duckdb, numpy as np, pandas as pd
from sbmodel import rules as R, strict as S

c = duckdb.connect("base.db", read_only=True)
c.sql("set memory_limit='6GB'")
E = c.sql("select e from wk where d = timestamp '2026-11-09'").fetchall()[0][0]
ws = c.sql(
    f"select w, na, both_, z from cand90 where e={E} and n>=50 and z>1.96 and pnl>0 order by hash(w) limit 300"
).df()
c.register("ws_", ws)
ps = c.sql(f"select * from kp where w in (select w from ws_) and gs<{E} and gs>={E}-90*86400").df()
rs = (
    c.sql(
        f"select w,sport::varchar sport,mt::varchar mt,n,lc/(stddev_)z from (select *, sdl/sqrt(n) stddev_ from rs90 where e={E} and w in (select w from ws_))"
    )
    .df()
    .set_index(["w", "sport", "mt"])
)
n = bad = 0
worst = 0
flips = {}
for w, g in ps.groupby("w"):
    # stake in dollars, prices as the live tables keep them
    rows = [
        dict(
            condition_id=r.cid,
            token_id=r.tid,
            buy_shares=r.bs,
            sell_shares=r.ss,
            sport=str(r.sport),
            market_type=str(r.mt),
            avg_price=r.px,
            lag_price=None if pd.isna(r.lag) else r.lag,
            close_price=None if pd.isna(r.cl) else r.cl,
            settled=not pd.isna(r.payout),
            payout=None if pd.isna(r.payout) else r.payout,
        )
        for r in g.itertuples()
    ]
    st = R.stats_of(rows)
    q = ws[ws.w == w].iloc[0]
    for (ww, sp, mt), x in rs[rs.index.get_level_values(0) == w].iterrows():
        if x.n < 20:
            continue
        n += 1
        z = st["copy_z"].get((sp, mt))
        a = (z is not None and z > 1.96, st["per_day"] <= 20, st["both_pct"] <= 5)
        b = (x.z > 1.96, q.na / 90 <= 20, q.both_ <= 0.05)
        for k, i, j in zip(S.CHECKS, a, b):
            if i != j:
                flips[k] = flips.get(k, 0) + 1
        bad += a != b
        if z is not None:
            worst = max(worst, abs(z - x.z))
print("bettor x sport x type records", n, "different answers", bad, flips, "largest gap in z", round(worst, 3))
