"""Grades every day at 8:41 AM Toronto (usable from 35 min later), as sbmodel/scoring.py and rules.stats_of do."""
import duckdb,time,pandas as pd,datetime as dt
from zoneinfo import ZoneInfo
t=time.time(); TZ=ZoneInfo('America/Toronto')
c=duckdb.connect('live.db'); c.sql("attach 'b.db' as b (read_only)"); c.sql("set threads=2; set memory_limit='6GB'; set temp_directory='tmp'; set preserve_insertion_order=false")
days=[dt.datetime(2026,9,6,8,41,tzinfo=TZ)+dt.timedelta(days=i) for i in range(111)]
SETTLE=6*3600   # a game counts as settled six hours after its start
c.sql("create or replace table kk as select w,tid,cid,sport||'|'||mt cell,sport,gs,bu,bs,px,cl,lag,payout,kind,sold,cp,lc,pnl from b.kp where payout is not null and w in (select w from b.kp where kind=0 group by 1 having count(*)>=50 or (count(*)>=5 and avg(bu)>=10000))")
print(c.sql("select count(*),count(distinct w) from kk"))
for i,d in enumerate(days):
    e=int(d.timestamp()); w0=f"gs>={e}-90*86400 and gs<{e}-{SETTLE}"
    pre='create or replace table gr as ' if i==0 else 'insert into gr '
    c.sql(f"""create or replace temp table x as select * from kk where {w0}""")
    c.sql(pre+f"""select {e}::bigint e, a.*, both_, lc_/nullif(sd/sqrt(n),0) z from
     (select w,count(*) na, count(*) filter(where kind=0) n, avg(lc) filter(where kind=0) lc_, stddev(lc) filter(where kind=0) sd, sum(pnl) filter(where kind=0) pnl, median(bu) filter(where kind=0) med,
       avg(bu) filter(where kind=0) avgbet, avg(sold::int) sold, avg((kind=4)::int) nc, avg((kind=2)::int) fl, avg((kind=3)::int) om, count(*) filter(where kind=3) omn from x group by w) a
      join (select w, avg((k>1)::int) both_ from (select w,cid,count(*) k from x group by all) group by w) b using(w)
      where (n>=50 and lc_>0 and pnl>0 and lc_/nullif(sd/sqrt(n),0)>1.0) or (n between 5 and 49 and avgbet>=10000 and lc_>0 and pnl>0)""")
    pre='create or replace table rc as ' if i==0 else 'insert into rc '
    c.sql(pre+f"""select {e}::bigint e, x.w, cell, count(*) n, avg(cp) cp, stddev(cp) sdp, avg(lc) filter(where cl between 0.015 and 0.985) lc, count(lc) filter(where cl between 0.015 and 0.985) nl, stddev(lc) filter(where cl between 0.015 and 0.985) sdl from x join (select w from gr where e={e}) g using(w) where kind=0 group by x.w,cell""")
c.sql("alter table gr add column role_ok boolean"); 
c.sql("update gr set role_ok = nc<=0.5 and fl<=0.5 and not(omn>=5 and om>=0.1) and both_<=0.25 and ((n>=50 and z>1.96) or (n<50 and avgbet>=10000))")
print(c.sql("select to_timestamp(e) d,count(*) filter(where role_ok) tails,count(*) filter(where role_ok and both_<=.05 and na/90<=20) busyok from gr group by 1 order by 1").df().iloc[::10].to_string()); print(time.time()-t)
