"""replay vs the live log: same side and time -> price, entry, record"""
import os,pandas as pd,duckdb,numpy as np
from qsim import Q,rt
r=pd.read_csv(os.environ['EXPORT']+'/rule_picks.csv',dtype={'token_id':str}); r['td']=pd.to_datetime(r.decided_at,format='ISO8601').astype('int64')//10**(9 if str(pd.to_datetime(r.decided_at,format='ISO8601').dtype).find('ns')>0 else 6)
c=duckdb.connect('b.db',read_only=True); k=c.sql("select token,tid,cid,oi,gs,payout from cat").df()
x=r.merge(k,left_on='token_id',right_on='token'); q=Q(x.cid,x.oi,x.td); x['b']=rt(q[:,0]); x['age']=np.minimum(q[:,2],q[:,3])
y=x[x.my_price.notna()&(x.b>0)]; e=100*(y.b-y.my_price)
print(len(r),len(x),len(y),'bid error c: mean %.2f median %.2f, within 1c %.2f, within 2c %.2f'%(e.mean(),e.median(),(e.abs()<1.01).mean(),(e.abs()<2.01).mean()))
z=y[y.age<3600]; e=100*(z.b-z.my_price); print('fresh',len(z),e.mean(),(e.abs()<1.01).mean())
u=r[~r.token_id.isin(k.token)]; print('unmatched',len(u),pd.to_datetime(u.game_start,format='ISO8601').dt.strftime('%m-%d').value_counts().to_dict())
cl=c.sql("select cid,close0 from closes").df(); y=y.merge(cl,on='cid'); y['c']=np.where(y.oi==0,y.close0,1-y.close0); g=y[y.close_price.notna()]; e=100*(g.c-g.close_price); print('close vs live',len(g),e.mean(),(e.abs()<2.01).mean())
from qsim import F
g=g[g.filled.notna()]; f=F(g.cid,g.oi,g.td,g.my_price,g.gs); ft=~np.isnan(f[:,0]); lf=g.filled.astype(str).str.lower().isin(['true','t']).to_numpy(); print('fill live',lf.mean(),'touch',ft.mean(),'thru',(~np.isnan(f[:,1])).mean(),'agree',(lf==ft).mean(), 'n',len(g))
