"""the best together, built up on the first 60 days only: add the change with the surest CLV gain while CLV and ROI both rise"""
import json; from comb import *
S=1795582800; R=pd.read_pickle('tune.pkl'); C=[n for n in R[R.go].name if n not in('cap300','cap1000')]; vs=V(json.load(open('badcells.json')))
D=full('hourly'); D=D[(D['T']<S)&D.w.isin(ids())]; dl=prep(D,LIVE); base=go(D,{},dl); cur=[]; b0=base; r0=rep(b0)
key=lambda n:next(iter(vs[n])) if not({'extra','post'}&set(vs[n])) else n
while True:
    best=None
    for n in C:
        if n in cur or key(n) in [key(m) for m in cur]: continue
        b=go(D,comb(vs,cur+[n]),dl); r=rep(b)
        if r['filled']<200 or r['clv']<=r0['clv'] or r['roi']<=r0['roi']: continue
        g=gain(b[b.touch],b0[b0.touch]); t=g[0]/g[1]
        if best is None or t>best[0]: best=(t,n,b,r)
    if best is None or best[0]<=0.25: break       # under half a standard error adds nothing but another chance to be fooled
    cur.append(best[1]); b0,r0=best[2],best[3]; h=rep(b0,'thru'); print(cur,{k:float(r0[k]) for k in('filled','clv','clv95','roi','roi95','pnl')},'thru',float(h['clv']),round(best[0],2),flush=True)
json.dump(cur,open('combo.json','w')); print('two:',cur[:2],'three:',cur[:3])
