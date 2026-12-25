import duckdb, time

c = duckdb.connect("base.db")
c.sql("set memory_limit='11GB'; set threads=4; set preserve_insertion_order=false; set temp_directory='tmp'")
t = time.time()


def q(s, n=""):
    c.sql(s)
    print(n, round(time.time() - t), flush=True)


q(
    "create or replace table cu as select distinct e,w from (select e,w from cand30 union all select e,w from cand60 union all select e,w from cand90 union all select e,w from cand180)",
    "cu",
)
q(
    "create or replace table med as select cu.e,cu.w,coalesce(a.med,b.med,d.med,g.med) med from cu left join ws90 a using(e,w) left join ws30 b using(e,w) left join ws60 d using(e,w) left join ws180 g using(e,w)",
    "med",
)
q("""create or replace table fw as select f.* from f where w in (select w from cu)""", "fw")
q(
    """create or replace table sg0 as with b as (select w,tid,cid,oi,gs,ts,seq,px,usdc,sh,tk, sum(usdc) over ww cu, sum(sh) over ww cs, sum(case when tk then usdc else 0 end) over ww ct
   from fw where buy window ww as (partition by w,tid order by seq rows unbounded preceding)),
 j as (select m.e,m.med,b.* from b join med m on m.w=b.w and b.ts>=m.e-86400*7 and b.ts<m.e+7*86400 and b.gs>=m.e and b.gs<m.e+21*86400),
 a as (select e,w,tid,any_value(cid) cid,any_value(oi) oi,any_value(gs) gs,any_value(med) med,min(ts) t1, max(cu) stake,
  min(ts) filter(where cu>=med) t0, min(ts) filter(where cu>=2*med) t2x, min(ts) filter(where cu>=5*med) t5x, max(ts) tl,
  arg_min(cu/cs,cu) filter(where cu>=med) entry0, arg_max(cu/cs,cu) entryl, arg_min(ct/cu,cu) filter(where cu>=med) tkshare from j group by e,w,tid)
 select a.*, k.sport,k.mt,k.ev,k.line,k.payout, fe.md fee from a join cat k using(tid) left join 'fee.parquet' fe using(tid) where coalesce(t0,tl)>=e and coalesce(t0,tl)<e+7*86400 and k.payout is not null and k.payout<>0.5""",
    "sg0",
)
q(
    """create or replace table sg as select s.*, x.ts0 tsell, o.t0o from sg0 s left join (select w,tid,min(ts) ts0 from fw where not buy group by 1,2) x using(w,tid)
  left join (select w,cid,oi,min(ts) t0o from fw where buy group by 1,2,3) o on o.w=s.w and o.cid=s.cid and o.oi=1-s.oi""",
    "sg",
)
print(c.sql("select count(*), count(t0), count(distinct cid) from sg"))
import numpy as np

r = c.sql(
    "select ev.cid,ev.ts,ev.isbid,ev.p0,ev.usdc from ev where cid in (select distinct cid from sg) order by cid,seq"
).fetchnumpy()
np.savez("ev.npz", **{k: np.asarray(v) for k, v in r.items()})
print(len(r["cid"]), round(time.time() - t))
