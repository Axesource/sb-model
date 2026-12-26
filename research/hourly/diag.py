"""after the test: how steady is the one change that passed? (not used to choose it)"""
from var import *
import var
S=1795582800; I=ids(); H,O,N=[full(x) for x in('hourly','old13','onhour')]
mix={'15 live':H,'15+3 nights':pd.concat([H,O[O.hour.isin([2,6,22])]]).reset_index(drop=True),'old13':O,'onhour':N}
for n,d in mix.items():
  for who in('tracked','all'):
    d1=(d[d.w.isin(I)] if who=='tracked' else d).reset_index(drop=True); var._SC['x']=np.unique(d1['T']); dl=prep(d1,LIVE); b0=go(d1,{},dl)
    for z in ((2.25,2.5,2.75,3.) if n=='15 live' else (2.5,)):
        b=go(d1,dict(z=z),dl); o=f"{n} {who} z{z}: "
        for p,m in (('90d',lambda b:b['T']>0),('f60',lambda b:b['T']<S),('l30',lambda b:b['T']>=S)):
            x,y=b[m(b)],b0[m(b0)]; g=gain(x[x.touch],y[y.touch]); gh=gain(x[x.thru],y[y.thru]); gr=gain(x[x.touch],y[y.touch],'roi',True); r=rep(x); h=rep(x,'thru'); o+=f"| {p} n{r['filled']} clv {r['clv']}±{r['clv95']} ({g[0]:+.2f}±{g[1]:.2f}) thru {h['clv']} ({gh[0]:+.2f}±{gh[1]:.2f}) roi {r['roi']}±{r['roi95']} ({gr[0]:+.1f}±{gr[1]:.1f}) W{r['W']}-{r['L']} pnl {r['pnl']} dd {r['dd']}"
        print(o)
