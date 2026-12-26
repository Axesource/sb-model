import duckdb, time

c = duckdb.connect("base.db")
c.sql("set memory_limit='11GB'; set threads=4; set preserve_insertion_order=false; set temp_directory='tmp'")
t = time.time()


def q(s, n=""):
    c.sql(s)
    print(n, round(time.time() - t), flush=True)


q(
    """create or replace table f as select p.ts,p.seq,p.w,p.role='t' as tk,p.side='B' as buy,p.tid,c.cid,c.oi,(p.usdc/p.sh)::float px,p.usdc,p.sh,c.gs
 from 'pq/*.parquet' p join cat c using(tid) where p.usdc/p.sh between 0.001 and 0.9995 and c.gs<epoch(timestamp '2026-12-14')""",
    "f",
)
# Many fills share a block, so a second is not an order: seq (block, then log index) is, and every last price uses it.
# book evidence in outcome-0 terms, from resting orders
q(
    """create or replace table ev as select cid,ts,seq, (buy = (oi=0)) as isbid, (case when oi=0 then px else 1-px end)::float p0, usdc::float usdc, gs from f where not tk order by cid,seq""",
    "ev",
)
q(
    """create or replace table closes as with a as (select cid, any_value(gs) gs,
  arg_max(p0,seq) filter(where isbid) b, max(ts) filter(where isbid) bt, arg_max(p0,seq) filter(where not isbid) a, max(ts) filter(where not isbid) at_, arg_max(p0,seq) l, max(ts) lt,
  sum(p0*usdc) filter(where ts>=gs-900)/sum(usdc) filter(where ts>=gs-900) vw, sum(usdc) vol, count(*) n from ev group by cid)
 select *, coalesce(vw, case when b is not null and a is not null and a>b and a-b<0.08 then (a+b)/2 else l end)::float close0 from a""",
    "closes",
)
q(
    """create or replace table pk as select w,tid,any_value(cid) cid,any_value(oi) oi,any_value(gs) gs,
 sum(usdc) filter(where buy) bu, sum(sh) filter(where buy) bs, coalesce(sum(sh) filter(where not buy),0) ss,
 coalesce(sum(usdc) filter(where buy and not tk),0) mu, min(ts) filter(where buy) t1, max(ts) filter(where buy) t2, count(*) filter(where buy) nb
 from f group by w,tid having sum(usdc) filter(where buy)>=5""",
    "pk",
)
print(c.sql("select count(*),count(distinct w),count(distinct cid) from pk"))
q(
    """create or replace table lg as select pk.w,pk.tid,s.p0 from pk asof left join (select cid,ts,arg_max(p0,seq) p0 from ev group by cid,ts) s on pk.cid=s.cid and s.ts<=least(pk.t1+600,pk.gs-1)""",
    "lag",
)
q(
    """create or replace table pk2 as select pk.*, (pk.bu/pk.bs)::float px, (case when pk.oi=0 then cl.close0 else 1-cl.close0 end)::float cl, (case when pk.oi=0 then lg.p0 else 1-lg.p0 end)::float lag, k.payout, k.sport, k.mt, k.ev, k.line
 from pk join closes cl using(cid) join lg on lg.w=pk.w and lg.tid=pk.tid join cat k on k.tid=pk.tid""",
    "pk2",
)
print(c.sql("select count(*), avg(cl-px)*100 raw, avg(cl-lag)*100 lag, avg(payout-cl)*100 cal, count(payout) from pk2"))
