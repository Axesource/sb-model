"""Skill table by week, and every trade's contribution to its market's informed flow -> flow.npz (sorted by cid, seq)"""
import duckdb,numpy as np,time
t0=time.time()
c=duckdb.connect('/home/user/work/run/x.db'); c.execute("set threads=4; set memory_limit='11GB'; set temp_directory='/home/user/work/run/tmp'; set preserve_insertion_order=false")
c.execute("attach '/home/user/work/run/b.db' as b (read_only)")
K,K2=180.,120.
E0=1783944000   # Monday Jul 13 12:00 UTC
c.execute("create or replace table wk as select unnest(generate_series(0,24))::int k")
c.execute(f"alter table wk add column e bigint"); c.execute(f"update wk set e={E0}+604800*k")
c.execute(f"""create or replace table sk as with a as (
 select wk.k, p.w, count(*) n, avg(lc) m, stddev(lc) sd, median(bu) med, avg(bu) av from wk join b.kp p on p.kind=0 and p.lc is not null and p.gs>=wk.e-90*86400 and p.gs<wk.e-21600 group by all having count(*)>=5)
 select *, m*n/(n+{K}) s, m/nullif(sd/sqrt(n),0) z from a""")
print('sk',c.execute("select count(*), count(distinct w) from sk").fetchone(),time.time()-t0,flush=True)
c.execute(f"""create or replace table sks as with a as (
 select wk.k, p.w, p.sport, count(*) n, sum(lc) t from wk join b.kp p on p.kind=0 and p.lc is not null and p.gs>=wk.e-90*86400 and p.gs<wk.e-21600 group by all having count(*)>=5)
 select a.k,a.w,a.sport,a.n ns,(a.t+{K2}*sk.s)/(a.n+{K2}) ss from a join sk using(k,w)""")
print('sks',c.execute("select count(*) from sks").fetchone(),time.time()-t0,flush=True)
print(c.execute("select k,count(*) filter(where s>0.3) p3,count(*) filter(where s>0.6) p6,count(*) filter(where s>1) p10,count(*) filter(where s<-0.3) m3, count(*) filter(where s<-0.6) m6 from sk group by 1 order by 1").df().iloc[::4].to_string())
# trades from Jul 13 with the wallet's skill that week and its position in units of its usual stake
c.execute(f"""create or replace table ft as
 with t as (select f.cid,f.seq,f.ts,f.w,f.tk,(case when f.buy=(f.oi=0) then 1 else -1 end)::tinyint dir,f.usdc,(case when f.oi=0 then f.px else 1-f.px end)::float p0, least(24,greatest(0,floor((f.ts-{E0})/604800)))::int k, cat.sport
   from b.f f join (select distinct cid,sport from b.cat) cat using(cid) where f.gs>={E0}),
 j as (select t.*, sk.med, coalesce(sks.ss,sk.s) s, sk.z, sk.n from t left join sk on sk.k=t.k and sk.w=t.w left join sks on sks.k=t.k and sks.w=t.w and sks.sport=t.sport),
 u as (select *, sum(dir*usdc) over(partition by cid,w order by seq rows unbounded preceding) net from j)
 select cid,seq,ts,w,tk,dir,usdc,p0,s,z,n,med, (greatest(-2,least(2,net/greatest(coalesce(med,50),5)))-greatest(-2,least(2,(net-dir*usdc)/greatest(coalesce(med,50),5))))::float du from u""")
print('ft',c.execute("select count(*),avg((s is not null)::int),avg((abs(s)>0.3)::int) from ft").fetchone(),time.time()-t0,flush=True)
r=c.execute("""select cid,ts,seq,tk,dir,usdc,p0,coalesce(s,0)::float s,coalesce(z,0)::float z,coalesce(n,0)::int n,du from ft order by cid,seq""").fetchnumpy()
np.savez('/home/user/work/run/flow.npz',**{k:np.asarray(v) for k,v in r.items()})
print(len(r['cid']),time.time()-t0)
