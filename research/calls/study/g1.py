"""10-minute snapshots: which (market, time) pairs to look at -> run/snap.npz. A pair is kept when the market or a sibling traded in the 10 minutes before it."""
import os,sys,time,numpy as np,pandas as pd,numba as nb
os.chdir('/home/user/work/run'); sys.path.insert(0,'/home/user/sb-model/research/hourly')
from qsim import C,T,B,P,U,LO,HI,N
t0=time.time(); m=pd.read_parquet('mk.parquet'); G=600; T0=1785110400  # Jul 27 00:00 UTC
m=m[(m.vol>=600)&(m.gs>T0)&(m.gs<1798174800)].reset_index(drop=True)
LEAN=~m.sport.str.startswith('setka'); m=m[LEAN].reset_index(drop=True)
ev=pd.factorize(m.ev)[0]; m['e']=ev; m=m.sort_values(['e','cid']).reset_index(drop=True); st=np.r_[0,np.flatnonzero(np.diff(m.e.to_numpy()))+1,len(m)]
cid=m.cid.to_numpy(np.int64); gs=m.gs.to_numpy(np.int64)
@nb.njit
def build(st,cid,gs,T,LO,HI,G,T0,H,out_c,out_t,cap):
    k=0
    for e in range(len(st)-1):
        lo,hi=st[e],st[e+1]; g=gs[lo:hi].max(); a=max(T0,((g-H)//G)*G); nb_=int((g-a)//G)+1
        if nb_<=0: continue
        act=np.zeros(nb_+1,np.bool_)
        for i in range(lo,hi):
            j0=LO[cid[i]]+np.searchsorted(T[LO[cid[i]]:HI[cid[i]]],a-G); 
            for j in range(j0,HI[cid[i]]):
                b=(T[j]-a)//G+1
                if b>nb_: break
                if b>=0: act[b]=True
        for i in range(lo,hi):
            f=T[LO[cid[i]]]
            for b in range(nb_+1):
                t=a+b*G
                if act[b] and t>f and t<=gs[i]-600:
                    if k<cap: out_c[k]=i; out_t[k]=t
                    k+=1
    return k
cap=40_000_000; oc=np.empty(cap,np.int32); ot=np.empty(cap,np.int64); k=build(st,cid,gs,T,LO,HI,G,T0,48*3600,oc,ot,cap); print('pairs',k,time.time()-t0); oc=oc[:k]; ot=ot[:k]
s=pd.Series(oc).map(m.sport); print(s.value_counts().head(20).to_string())
m.to_parquet('smk.parquet'); np.savez('snap.npz',i=oc,t=ot); print(len(m),m.ev.nunique(),time.time()-t0)
