"""Every (scan, tail, side) with what was known at the scan. usage: p04.py <schedule> <out> ; schedule: hourly | old13 | h24"""
import duckdb,time,sys,datetime as dt,numpy as np,pandas as pd
from zoneinfo import ZoneInfo
from qsim import Q,F,rt
t0=time.time(); TZ=ZoneInfo('America/Toronto'); sch,out=sys.argv[1],sys.argv[2]
SL={'live18':[(2,41),(6,41)]+[(h,50) for h in range(7,22)]+[(22,41)],'hourly':[(h,50) for h in range(7,22)],'onhour':[(h,0) for h in range(8,22)],'old13':[(2,41),(6,41),(8,41)]+[(h,41) for h in range(11,20)]+[(22,41)]}[sch]
D0=dt.date(2026,9,7); ND=int(sys.argv[3]) if len(sys.argv)>3 else 90
sc=[]
for i in range(ND):
    d=D0+dt.timedelta(days=i)
    for h,m in SL: sc.append((int(dt.datetime(d.year,d.month,d.day,h,m,tzinfo=TZ).timestamp()),h))
sc=pd.DataFrame(sc,columns=['T','hour'])
c=duckdb.connect('live.db',read_only=True); c.sql("attach 'b.db' as b (read_only)"); c.sql("set threads=4; set memory_limit='8GB'; set temp_directory='tmp'")
es=np.sort(c.sql("select distinct e from gr").df().e.to_numpy())
sc['e']=es[np.searchsorted(es+2100,sc['T'],side='right')-1]
c.register('sc',sc)
# cumulative position of every graded wallet
c.sql("create temp table fw as select w,tid,cid,oi,gs,ts,seq,buy,px,usdc,sh from b.f where w in (select distinct w from gr) and gs>=(select min(T) from sc)")
c.sql("""create temp table cu as select w,tid,cid,oi,gs,ts,seq, sum(case when buy then usdc else 0 end) over ww bu, sum(case when buy then sh else 0 end) over ww bs, sum(case when buy then 0 else sh end) over ww ss,
  min(case when buy then ts end) over ww t1 from fw window ww as (partition by w,tid order by seq rows unbounded preceding)""")
c.sql("create temp table cu1 as select * from (select *, row_number() over(partition by w,tid,ts order by seq desc) r from cu) where r=1")
c.sql("create temp table pr as select w,tid,any_value(cid) cid,any_value(oi) oi,any_value(gs) gs,min(ts) a from fw group by w,tid")
d=c.sql("""with p as (select sc.T,sc.hour,sc.e,g.w,g.med,g.z wz,g.role_ok,g.both_,g.sold wsold,g.na,g.n wn,pr.tid,pr.cid,pr.oi,pr.gs from sc join gr g on g.e=sc.e join pr on pr.w=g.w and pr.a<=sc.T and pr.gs>sc.T+240 and pr.gs<sc.T+36*3600)
 select p.*, cu1.bu,cu1.bs,cu1.ss,cu1.t1 from p asof join cu1 on p.w=cu1.w and p.tid=cu1.tid and cu1.ts<=p.T""").df()
d=d[(d.bu>=5)&(d.ss<0.5*d.bs)].reset_index(drop=True)
print(len(d),time.time()-t0,flush=True)
c.register('d',d[['T','w','tid']].assign(i=np.arange(len(d)),e=d.e))
x=c.sql("""select d.i,k.sport,k.mt,k.ev,k.line,k.payout,k.outcome,(case when k.oi=0 then cl.close0 else 1-cl.close0 end) cl,r.n rn,r.cp,r.lc,r.nl,r.sdl from d join b.cat k using(tid) left join b.closes cl on cl.cid=k.cid left join rc r on r.e=d.e and r.w=d.w and r.cell=k.sport||'|'||k.mt order by d.i""").df()
d=pd.concat([d,x.drop(columns='i')],axis=1)
u=d[['T','tid','cid','oi','gs','cl','payout']].drop_duplicates(['T','tid']).reset_index(drop=True); u['td']=u['T']+240
q=Q(u.cid,u.oi,u.td)
for i,k in enumerate(['bid0','ask','agb','aga','vol','mom','imb','lastbuy']): u[k]=q[:,i]
u['bid']=rt(u.bid0); ok=u.bid.between(0.005,0.99); fl=np.full((len(u),2),np.nan)
fl[ok]=F(u.cid[ok],u.oi[ok],u.td[ok],u.bid[ok],u.gs[ok]); u['ft']=fl[:,0]; u['fs']=fl[:,1]
d=d.merge(u.drop(columns=['cid','oi','gs','cl','payout']),on=['T','tid'],how='left')
d.to_parquet(out); print(len(d),len(u),time.time()-t0)
