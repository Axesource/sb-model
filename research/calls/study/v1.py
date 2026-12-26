"""Is close0 (last-15-minute average price) the right yardstick? payout against close0, last price, last mid. Older games only."""
import os,numpy as np,pandas as pd,duckdb,statsmodels.api as sm
os.chdir('/home/user/work/run'); CUT=1793491200
c=duckdb.connect('b.db',read_only=True)
d=c.execute("select cl.*, k.payout pay0, k.sport, k.mt, k.ev from closes cl join cat k on k.cid=cl.cid and k.oi=0 where cl.gs<? and cl.vol>5000",[CUT]).df()
d=d[d.pay0.isin([0,1])]; d['mid']=(d.b+d.a)/2; d['age']=d.gs-d['lt']
print(d[['b','a','l','vw','close0','mid','age']].describe().round(3).to_string())
x=d[d.close0.between(.05,.95)&d.mid.between(.02,.98)&((d.a-d.b).abs()<.1)]
print(len(x),'mean payout-close0 %.4f'%(x.pay0-x.close0).mean(),'brier close0 %.5f last %.5f mid %.5f'%tuple(((x.pay0-x[k])**2).mean() for k in ('close0','l','mid')))
r=sm.OLS(x.pay0-x.close0,sm.add_constant(pd.DataFrame({'last-close0':x.l-x.close0,'mid-close0':x['mid']-x.close0}))).fit(cov_type='cluster',cov_kwds={'groups':pd.factorize(x.ev)[0]}); print(r.summary().tables[1])
r=sm.OLS(x.pay0-x.close0,sm.add_constant(pd.DataFrame({'mid-close0':x['mid']-x.close0}))).fit(cov_type='cluster',cov_kwds={'groups':pd.factorize(x.ev)[0]}); print(r.summary().tables[1])
print('sd of mid-close0 in cents', 100*(x['mid']-x.close0).std(), (x['mid']-x.close0).abs().gt(.02).mean())
# filled bets: payout against close0
R=pd.read_parquet('x1.parquet')
for th in (0,.5,1):
    z=R[R.ap>=th].drop_duplicates('cid'); z=z[z.pay.isin([0,1])]
    for nm,k in (('thru fill',z.e_thru),('touch fill',z.e_touch),('no thru',~z.e_thru)):
        q=z[k]; e=(q.pay-q.c); s=e.groupby(q.ev).sum(); print(f'model>{th} {nm:10} n {len(q)} payout-close0 {100*e.mean():+.2f}c ±{100*np.sqrt(((e-e.mean()).groupby(q.ev).sum()**2).sum())/len(q):.2f}')
