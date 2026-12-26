"""Idea 12: a second learner for what a filled buy is worth, averaged with the call by rank. Both periods."""
import sys; sys.path.insert(0,'/home/user/work'); from chk import *; import g9; from g9 import twoside,sides
import lightgbm as lgb
X,I,t,gs,mid,g=tab(sel); D=sides(sel,I,t,gs); Z=twoside(X)[['side']+MK+S1+S2+S3+S4C]; del X; y=np.clip(100*(D.c-D.b),-12,12).to_numpy(); th=D.tthru.notna().to_numpy(); to=D.ttouch.notna().to_numpy(); fw=np.where(th,1.,np.where(to,.5,0.)); nI=np.bincount(D.I,weights=(fw>0)); w=fw/np.sqrt(np.maximum(nI[D.I],1)); u=np.random.default_rng(1).random(len(D))<.25; p=np.full(len(D),np.nan,np.float32); tt=D.t.to_numpy(); gg=D.gs.to_numpy(); say('ready')
for s in np.arange(1788739200,LIM,14*DAY):
    tr=np.flatnonzero((gg<s)&(fw>0)&u); te=np.flatnonzero((tt>=s)&(tt<s+14*DAY)); b=lgb.train({**LP,'min_child_samples':600,'num_leaves':24},lgb.Dataset(Z.iloc[tr],y[tr],weight=w[tr],categorical_feature=['grp','mt']),200); p[te]=b.predict(Z.iloc[te]); say('fit',len(tr))
D['q']=p; a=P_('all'); D['p']=np.r_[a,-a]; np.save('F_q.npy',p); D=D[D.q.notna()&D.p.notna()]
for k in ('older','newer'):
    d=per(D,k).copy(); d['r']=(d.p.rank(pct=True)+d.q.rank(pct=True))/2
    for n in (100000,50000,20000):
        for c_ in ('p','q','r'):
            z=d.nlargest(n,c_).sort_values('t'); f,l=fl(z,['cid','oi']); print(f"{k} best {n//1000}k by {dict(p='the call',q='the second learner',r='both')[c_]:19} first {len(f):5} {f2(cse(cents(f),f.ev))} | last {len(l):5} {f2(cse(cents(l),l.ev))}",flush=True)
