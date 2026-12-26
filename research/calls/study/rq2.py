"""With the real book in hand: is our fair price the real midpoint plus the call, or our own midpoint plus the call? (real quotes, Dec 11 on)"""
import sys,io,contextlib; sys.path.insert(0,'/home/user/work')
with contextlib.redirect_stdout(io.StringIO()): import rq
from rq import *
import statsmodels.api as sm
b,a=L('bid')[sel],L('ask')[sel]; I_=L('i')[sel]; t_=L('t')[sel]; ok_=~np.isnan(p); Q=pd.DataFrame(dict(cid=m.cid.to_numpy()[I_[ok_]].astype('int64'),ts=t_[ok_].astype('int64'),im=((a+b)/2)[ok_].astype(float))); z=d.merge(Q,on=['cid','ts']); z['im']=np.where(z.oi==0,z.im,1-z.im); z['mid']=(z.bid+z.ask)/2; z=z.drop_duplicates(['cid','oi']); X=pd.DataFrame(dict(call=z.call,gap=100*(z.im-z['mid']))); y=100*(z.c-z['mid']); r=sm.OLS(y,sm.add_constant(X)).fit(cov_type='cluster',cov_kwds={'groups':pd.factorize(z.ev)[0]}); print(len(z)); print(r.summary().tables[1])
