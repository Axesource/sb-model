"""the first 60 days: every change by itself -> tune.pkl, badcells.json"""
import sys,time,duckdb; from var import *
name=sys.argv[1] if len(sys.argv)>1 else 'hourly'
S=1795582800; D=full(name); D=D[D['T']<S]; T=D[D.w.isin(ids())]; dl=prep(T,LIVE); B=go(T,{},dl)
cells=B[B.touch&~B.void].assign(c=lambda x:x.sport+'|'+x.mt).groupby('c').clvc.agg(['size','mean']); bad=list(cells[(cells['mean']<0)].index)
import json; json.dump(bad,open('badcells.json','w'))
print(len(bad),'cells cut of',len(cells)); print(B.sport[B.touch].value_counts().head(40).to_dict())
b0=B[B.touch]; r0=rep(B); print('LIVE',{k:float(v) for k,v in r0.items()},'thru',float(rep(B,'thru')['clv']))
rows=[]
for n,p in V(bad).items():
    b=go(T,p,dl); r=rep(b); h=rep(b,'thru')
    g=gain(b[b.touch],b0) if r['filled']>5 else (np.nan,np.nan); gh=gain(b[b.thru],B[B.thru]) if h['filled']>5 else (np.nan,np.nan)
    ok=r['filled']>=100 and r['clv']>r0['clv'] and r['roi']>r0['roi'] and gh[0]>=0
    rows.append(dict(name=n,bets=r['bets'],filled=r['filled'],clv=r['clv'],dclv=round(g[0],2),e95=round(g[1],2),roi=r['roi'],roi95=r['roi95'],pnl=r['pnl'],dd=r['dd'],thruclv=h['clv'],dthru=round(gh[0],2),go=ok))
R=pd.DataFrame(rows); print(R.to_string()); R.to_pickle('tune.pkl')
