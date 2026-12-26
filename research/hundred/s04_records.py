import duckdb, time, sys

c = duckdb.connect("base.db")
c.sql("set memory_limit='11GB'; set threads=4; set preserve_insertion_order=false; set temp_directory='tmp'")
t = time.time()


def q(s, n=""):
    c.sql(s)
    print(n, round(time.time() - t), flush=True)


q(
    """create or replace table kp as select w,tid,cid,oi,gs,bu,bs,ss,mu,t1,px,cl,lag,payout,sport,mt,ev, ss>=0.25*bs as sold,
  (ss<=0.5*bs and abs(px-lag)<0.25 and px<0.97 and payout is not null and payout<>0.5 and cl between 0.015 and 0.985) as ok, cl/px-1 as cp, cl/lag-1 as lp, 100*(cl-lag) as lc, (payout*bs-bu) as pnl from pk2""",
    "kp",
)
q(
    "create or replace table wk as select unnest(generate_series(timestamp '2026-07-13', timestamp '2026-12-07', interval 7 day)) d"
)
q("alter table wk add column e bigint")
q("update wk set e=epoch(d)")
# One week at a time: all of them in one query spilled 40 GB to disk.
WEEKS = [r[0] for r in c.sql("select e from wk order by e").fetchall()]


def weekly(table, sql):
    for i, e in enumerate(WEEKS):
        c.sql((f"create or replace table {table} as " if i == 0 else f"insert into {table} ") + sql(e))
    print(table, round(time.time() - t), flush=True)


q(
    "create or replace table kk as select * from kp where w in (select w from kp where ok group by 1 having count(*)>=30)"
)
for L in (30, 60, 90, 180):
    weekly(
        f"ws{L}",
        lambda e: (
            f"""with x as (select {e}::bigint e, kk.* from kk where gs<{e} and gs>={e}-{L}*86400),
     m as (select e,w,cid,count(*) k from x group by all), mm as (select e,w,avg((k>1)::int) both_ from m group by all),
     a as (select e,w,count(*) na, avg(sold::int) sold, count(*) filter(where ok) n, avg(lc) filter(where ok) lc, stddev(lc) filter(where ok) sd, sum(pnl) filter(where ok) pnl, sum(bu) filter(where ok) stk,
       median(bu) filter(where ok) med, sum(mu)/sum(bu) mk, avg((not ok and ss>0.5*bs)::int) flip, avg(lc) filter(where ok and gs<e-{L}*43200) h1, avg(lc) filter(where ok and gs>=e-{L}*43200) h2,
       sum(lc*pow(0.5,(e-gs)/2592000.)) filter(where ok)/sum(pow(0.5,(e-gs)/2592000.)) filter(where ok) lcw, median(px) filter(where ok) mpx, avg((payout>0.5)::int) filter(where ok) win
       from x group by all having count(*) filter(where ok)>=30)
     select a.*, both_, lc/nullif(sd/sqrt(n),0) z from a join mm using(e,w)"""
        ),
    )
    q(
        f"""create or replace table cand{L} as select * from ws{L} where (z>1 or (z<-1.96 and pnl<0)) and flip<=0.5 and both_<=0.25"""
    )
    weekly(
        f"rs{L}",
        lambda e: (
            f"""select s.e,kk.w,kk.sport,kk.mt,count(*) n, avg(cp) cp, stddev(cp) sdp, avg(lp) lp, avg(greatest(-0.25,least(0.25,cp))) cpt, median(cp) cpm, sum(cp*bu)/sum(bu) cpw, avg(kk.lc) lc, stddev(kk.lc) sdl, sum(cp*pow(0.5,(s.e-gs)/2592000.))/sum(pow(0.5,(s.e-gs)/2592000.)) cpe
      from cand{L} s join kk using(w) where s.e={e} and kk.ok and kk.gs<{e} and kk.gs>={e}-{L}*86400 group by s.e,kk.w,kk.sport,kk.mt"""
        ),
    )
print(
    c.sql(
        "select e,count(*) filter(where n>=50 and z>1.96 and pnl>0) tails, count(*) filter(where n>=50 and z>3 and pnl>0) t3, count(*) filter(where n>=50 and z<-1.96 and pnl<0) fades,count(*) from cand90 group by 1 order by 1"
    )
    .df()
    .to_string()
)
