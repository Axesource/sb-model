"""Informed-flow features at every snapshot, own market and the game's other markets -> run/S/*.npy"""
import os,time,numpy as np,pandas as pd,numba as nb
os.chdir('/home/user/work/run'); t0=time.time(); say=lambda *a:print(*a,round(time.time()-t0,1),flush=True)
m=pd.read_parquet('smk2.parquet'); I=np.load('S/i.npy').astype(np.int64); TT=np.load('S/t.npy'); c=m.cid.to_numpy(np.int64)[I]; n=len(I); mid=(np.load('S/bid.npy')+np.load('S/ask.npy'))/2; save=lambda k,v:np.save(f'S/{k}.npy',np.asarray(v,np.float32))
F=np.load('flow.npz'); C=F['cid'].astype(np.int64); N=int(max(C.max(),c.max()))+2; LO=np.searchsorted(C,np.arange(N)); HI=np.searchsorted(C,np.arange(N),side='right'); ts=F['ts'].astype(np.int64); s=F['s'].astype(np.float64); zz=F['z']; nn=F['n']; du=F['du'].astype(np.float64); tk=F['tk'].astype(np.float64); us=F['usdc'].astype(np.float64); di=F['dir'].astype(np.float64); p0=F['p0'].astype(np.float64); say('loaded',len(C))
@nb.njit(parallel=True)
def loc(c,t,ts,LO,HI):
    o=np.zeros(len(c),np.int64)
    for i in nb.prange(len(c)):
        lo,hi=LO[c[i]],HI[c[i]]; o[i]=lo+np.searchsorted(ts[lo:hi],t[i],side='right')
    return o
W={'10m':600,'1h':3600,'6h':21600,'all':None}; e=loc(c,TT,ts,LO,HI); b={k:(LO[c] if h is None else loc(c,TT-h,ts,LO,HI)) for k,h in W.items()}; say('windows')
sp=np.maximum(s,0); sn=np.minimum(s,0)
Q={'pos':du*sp,'neg':du*sn,'tpos':du*sp*tk,'tneg':du*sn*tk,'hi':du*(s>.6),'zhi':du*(zz>2),'zlo':du*(zz<-2),'crowd':du*tk,'usd':di*us*np.clip(s,-3,3)/1000,'net':di*us*tk/1000,'big':di*us*(us>=1000)*tk/1000,'new':di*us*(nn<5)*(us>=300)/1000,'posu':np.abs(du)*sp,'posp':np.abs(du)*sp*p0,'vu':us*tk,'vp':us*tk*p0}
out={}
for k,v in Q.items():
    cs=np.concatenate([[0.],np.cumsum(v)])
    for w,lo in b.items(): out[k,w]=cs[e]-cs[lo]
    del cs
say('sums')
r1=lambda a:np.sign(a)*np.log1p(np.abs(a))
for k in ('pos','neg','tpos','tneg','hi','zhi','zlo','crowd','usd','net','big','new'):
    for w in W: save(f'f_{k}_{w}',r1(out[k,w]))
for w in ('1h','6h','all'):
    with np.errstate(all='ignore'):
        g=100*(out['posp',w]/out['posu',w]-mid); save('skv_'+w,np.where(out['posu',w]>.05,np.clip(g,-15,15),0)); g=100*(out['vp',w]/out['vu',w]-mid); save('vw_'+w,np.where(out['vu',w]>20,np.clip(g,-15,15),0))
    save('v_'+w,np.log1p(out['vu',w]))
say('own flow')
# the game's other markets, turned into this market's direction
eg=m.e.to_numpy(np.int64)[I]*2_000_000_000+TT; u,iv=np.unique(eg,return_inverse=True); kd=m.kind.to_numpy()[I]; d=m.dirn.to_numpy()[I]; tot=(kd==2)
for k in ('pos','tpos','neg','net','hi'):
    for w in ('10m','1h','6h','all'):
        x=out[k,w]; a=np.bincount(iv,d*x); bt=np.bincount(iv,np.where(tot,x,0)); save(f'x_{k}_{w}',r1(np.where(tot,bt[iv]-x,np.where(d!=0,d*(a[iv]-d*x),0))))
say('siblings flow')
# ratings price
S2=pd.read_parquet('s2.parquet'); D=(TT-TT%86400).astype(np.int64); key=lambda c_,d_:np.asarray(c_,np.int64)*100000+np.asarray(d_,np.int64)//86400; k2=key(S2.cid,S2.D); o=np.argsort(k2); k2=k2[o]; j=np.searchsorted(k2,key(c,D)); j=np.minimum(j,len(k2)-1); ok=k2[j]==key(c,D); save('rimp',np.where(ok,S2.rimp.to_numpy()[o][j],np.nan)); save('rn',np.where(ok,S2.rn.to_numpy()[o][j],np.nan)); say('ratings',ok.mean())
# the close
cm=pd.read_parquet('cm.parquet').set_index('cid').cm; y=cm.reindex(m.cid).to_numpy()[I]; save('cm',y); say('done')
