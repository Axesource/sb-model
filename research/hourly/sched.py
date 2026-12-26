"""which scans add what: the live 15 against the old 13 and mixes"""
from var import *
import sys
S=1795582800; I=ids(); H,O=[full(x) for x in('hourly','old13')]
O5=O.copy(); O5['tag']=O5.hour
night=O[O.hour.isin([2,6,22])]
mix={'15 live':H,'old 13':O,'15 + 2:41,6:41,10:41':pd.concat([H,night]),'15 + 2:41':pd.concat([H,O[O.hour==2]]),'15 + 6:41':pd.concat([H,O[O.hour==6]]),'15 + 10:41':pd.concat([H,O[O.hour==22]])}
res={}
import var
for who in('tracked','all'):
    for n,d in mix.items():
        d=(d[d.w.isin(I)] if who=='tracked' else d).reset_index(drop=True); var._SC['x']=np.unique(d['T']); res[n,who]=go(d,{})
    for p,m in (('90d',lambda b:b['T']>0),('first60',lambda b:b['T']<S),('last30',lambda b:b['T']>=S)):
        for n in mix:
            x=res[n,who]; x=x[m(x)]; y=res['15 live',who]; y=y[m(y)]; r=rep(x); g=gain(x[x.touch],y[y.touch]); gh=gain(x[x.thru],y[y.thru]); print(who[:4],p,n.ljust(24),f"n{r['filled']} pnl {r['pnl']} roi {r['roi']} clv {r['clv']} d {g[0]:+.2f}±{g[1]:.2f} thru d {gh[0]:+.2f}±{gh[1]:.2f}")
b=res['old 13','tracked']; print(b[b.touch].groupby('hour').agg(n=('clv','size'),clv=('clv','mean'),pnl=('pnl','sum')).round(2).T.to_string())
