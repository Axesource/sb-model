from h import *
import time

t0 = time.time()
w = (s.wn >= 30) & (s.wz > 1) & (s.rn >= 10) & ~here & (s.wboth <= 0.2) & s.usual_ok
D = dd(s[NB(w)]).copy()
print(len(D))
D["aid"] = np.arange(len(D))
c = duckdb.connect("base.db", read_only=True)
c.sql("set memory_limit='10GB'")
c.register("dd_", D[["aid", "e", "cid", "oi", "td"]])
x = c.sql("""with q as (select d.aid, (k.oi=d.oi) as same, w.lc*w.n/(w.n+150) sc, w.z, w.n, w.pnl, k.t1>d.td-7200 as recent from dd_ d join kp k on k.cid=d.cid and k.t1<d.td join ws90 w on w.e=d.e and w.w=k.w where w.n>=30)
 select aid, sum(case when same then sc else -sc end) sflow, sum(case when recent then (case when same then sc else -sc end) else 0 end) sflow2, sum(case when same then greatest(z,-5) else -greatest(z,-5) end) zflow,
  count(*) filter(where same and z>1.96 and pnl>0 and n>=50) nf2, count(*) filter(where not same and z>1.96 and pnl>0 and n>=50) na2, count(*) filter(where same and z<-1.96 and pnl<0) ff2, count(*) filter(where not same and z<-1.96 and pnl<0) fa2, count(*) filter(where same)-count(*) filter(where not same) crowd from q group by 1""").df()
D = D.merge(x, on="aid", how="left").fillna({k: 0 for k in x.columns})
# close-to-entry trend, price of tail relative to market when buying
for k in (0, 1, 2, 3):
    b = D.bid - k / 100
    f = F(D.cid, D.oi, D.td, b, D.gs)
    D[f"t{k}"] = ~np.isnan(f[:, 0])
    D[f"s{k}"] = ~np.isnan(f[:, 1])
D["base"] = D.tid.isin(BASE.tid)
D.to_pickle("D.pkl")
print(len(D), D.base.sum(), time.time() - t0)
