"""confidence hits for the rows that pass the rules before the strict tests. usage: p05 in out"""
import sys,duckdb,numpy as np
from eng import *
f=sys.argv[1]; d=load(f); d['row']=np.arange(len(d))
r=d.rn>=20
x=d[r&(d.cp>0)&(d.bid>0)&(d.role_ok)][['row','e','w','sport','mt','entry','bid']].copy(); x['gap']=x.bid/x.entry-1; x['cell']=x.sport+'|'+x.mt
u=x.drop_duplicates(['e','w','cell','gap'])[['e','w','cell','gap']]
c=duckdb.connect('b.db',read_only=True); c.sql("set threads=4; set memory_limit='10GB'"); c.register('u',u)
# hits: past bets whose CLV beat the gap = n - rank of the gap among them, by an asof join on the sorted past
h=c.sql("""with g as (select distinct e,w,cell from u), p as (select g.e,g.w,g.cell,k.cp, row_number() over(partition by g.e,g.w,g.cell order by k.cp) rk from g join kk k on k.w=g.w and k.cell=g.cell and k.kind=0 and k.gs>=g.e-90*86400 and k.gs<g.e-21600)
 select u.*, coalesce(p.rk,0) le_ from u asof left join p on u.e=p.e and u.w=p.w and u.cell=p.cell and u.gap>=p.cp""").df()
x=x.merge(h,on=['e','w','cell','gap']); d['nle']=np.nan; d.loc[x.row.to_numpy(),'nle']=x.le_.to_numpy()
d['conf']=100*(d.rn-d.nle+25)/(d.rn+50); from news import News; d['nonews']=News().nonews(d); d[['conf','nonews']].to_parquet(sys.argv[2]); print(d.conf.describe(),len(d))
