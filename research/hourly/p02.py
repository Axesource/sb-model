"""base tables. usage p02.py"""
import duckdb,time,glob,os,numpy as np
t=time.time(); T='/home/user/tape/raw'
END=int(os.environ.get('END',1798200000))   # games starting before this (Dec 25 12:00 UTC)
if os.path.exists('b.db'): os.remove('b.db')
c=duckdb.connect('b.db'); c.sql("set threads=4; set memory_limit='11GB'; set preserve_insertion_order=false; set temp_directory='tmp'")
def q(s,n):
    c.sql(s); print(n,round(time.time()-t),flush=True)
q(f"""create table cat0 as select tid::int tid, token, condition_id, outcome_index::tinyint oi, outcome, sport, market_type mt, try_cast(line as double) line, try_cast(gs as bigint) gs, regexp_replace(event_slug,'-more-markets$','') ev, try_cast(payout as double) payout, closed
 from read_csv('{T}/catalogue.csv.gz',header=true,quote='"',escape='"',all_varchar=true) where try_cast(gs as bigint) between 1782600000 and {END}""",'cat')
q("create table cat as select cat0.*, dense_rank() over(order by condition_id)::int cid from cat0",'cid')
src="['pq/*.parquet','ppq/*.parquet']" if glob.glob('ppq/*.parquet') else "['pq/*.parquet']"
q(f"create table wal as select wallet, row_number() over()::int w from (select distinct wallet from read_parquet({src}))",'wal')
q(f"""create table f as select p.ts::int ts,p.seq,wal.w,p.tk,p.buy,p.tid,cat.cid,cat.oi,(p.usdc/p.sh)::float px,p.usdc,p.sh,p.fee,cat.gs::int gs from read_parquet({src}) p join cat on cat.tid=p.tid join wal using(wallet)
 where p.usdc/p.sh between 0.001 and 0.9995 and p.ts<cat.gs""",'f')
if len(src)>20: q("delete from f where rowid in (select rowid from (select rowid, row_number() over(partition by seq,w,tid order by rowid) r from f where seq>=99469992000000) where r>1)",'dedupe')
q("""create table ev as select cid,ts,seq,(buy=(oi=0)) isbid,(case when oi=0 then px else 1-px end)::float p0,usdc,gs from f where not tk order by cid,seq""",'ev')
q("""create table closes as with a as (select cid,any_value(gs) gs, arg_max(p0,seq) filter(where isbid) b, arg_max(p0,seq) filter(where not isbid) a, arg_max(p0,seq) l, max(ts) lt,
 sum(p0*usdc) filter(where ts>=gs-900)/sum(usdc) filter(where ts>=gs-900) vw, sum(usdc) vol from ev group by cid)
 select *, coalesce(vw, case when b is not null and a is not null and a>b and a-b<0.08 then (a+b)/2 else l end)::float close0 from a""",'closes')
q("""create table pk as select w,tid,any_value(cid) cid,any_value(oi) oi,any_value(gs) gs,sum(usdc) filter(where buy) bu,sum(sh) filter(where buy) bs,coalesce(sum(sh) filter(where not buy),0) ss,coalesce(sum(usdc) filter(where not buy),0) su,coalesce(sum(fee) filter(where buy),0) fee,min(ts) filter(where buy) t1,max(ts) t2,count(*) n
 from f group by w,tid having sum(usdc) filter(where buy)>=5""",'pk')
q("create table evs as select cid,ts,arg_max(p0,seq) p0 from ev group by cid,ts",'evs')
q("create table lg as select pk.w,pk.tid,s.p0 from pk asof left join evs s on pk.cid=s.cid and s.ts<=least(pk.t1+600,pk.gs-1)",'lg')
q("""create table kp as select *, case when px=0 then 1 when ss>0.5*bs then 2 when abs(px-lag)>=0.25 then 3 when px>=0.97 then 4 when payout=0.5 then 5 else 0 end::tinyint kind,
 ss>=0.25*bs sold, cl/px-1 cp, 100*(cl-lag) lc, payout*greatest(bs-ss,0)+su-bu-fee pnl from (
 select pk.*, (pk.bu/pk.bs)::float px, (case when pk.oi=0 then cl.close0 else 1-cl.close0 end)::float cl, (case when pk.oi=0 then lg.p0 else 1-lg.p0 end)::float lag, k.payout,k.sport,k.mt from pk join closes cl using(cid) join lg using(w,tid) join cat k using(tid))""",'kp')
print(c.sql("select count(*),count(distinct w),count(payout), avg(lc) from kp"))
r=c.sql("select cid,ts,isbid,p0,usdc from ev order by cid,seq").fetchnumpy()
np.savez('ev.npz',**{k:np.asarray(v) for k,v in r.items()}); print(len(r['cid']),time.time()-t)
