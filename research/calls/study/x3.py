"""Buying at the ask on the combined model's strongest calls, at prices somebody really paid after our decision. Older games only."""
import os,sys,time,numpy as np,pandas as pd,numba as nb
os.chdir('/home/user/work/run'); sys.path.insert(0,'/home/user/work')
from x1 import T,B,P,U,LO,HI,cse
@nb.njit(parallel=True)
def nextbuy(cid,oi,t0,t1,T,B,P,U,LO,HI):
    """price and time of the first buy (taker) of our side in (t0,t1); and the first sell into the bid"""
    n=len(cid); o=np.full((n,4),np.nan)
    for i in nb.prange(n):
        lo,hi=LO[cid[i]],HI[cid[i]]; j=lo+np.searchsorted(T[lo:hi],t0[i],side='right')
        while j<hi and T[j]<t1[i]:
            p=P[j] if oi[i]==0 else 1-P[j]; s=B[j] if oi[i]==0 else not B[j]
            if (not s) and np.isnan(o[i,0]): o[i,0]=p; o[i,1]=T[j]
            if s and np.isnan(o[i,2]): o[i,2]=p; o[i,3]=T[j]
            if not np.isnan(o[i,0]) and not np.isnan(o[i,2]): break
            j+=1
    return o
fee=lambda p:.05*p*(1-p)
if __name__=='__main__':
    R=pd.read_parquet('x1.parquet'); 
    for w in (600,3600):
        o=nextbuy(R.cid.to_numpy(np.int64),R.oi.to_numpy(np.int64),(R.t+30).to_numpy(np.int64),np.minimum(R.t+w,R.gs).to_numpy(np.int64),T,B,P,U,LO,HI); R['pa']=o[:,0]; R['pb']=o[:,2]
        for th in (1,1.5,2,2.5):
            z=R[R.ap>=th]; q=z[z.pa.notna()].drop_duplicates('cid'); q=q[q.pa<=q.a+.011]
            e=100*(q.c-q.pa-fee(q.pa)); a=cse(e,q.ev); q0=z.drop_duplicates('cid'); e0=100*(q0.c-q0.a-fee(q0.a)); a0=cse(e0,q0.ev); r=cse(100*(q.pay-q.pa-fee(q.pa)),q.ev)
            m=z[z.pb.notna()].drop_duplicates('cid'); am=cse(100*(m.c-m.pb),m.ev)
            print(f"next {w//60:2}min model>{th}c quoted ask n {len(q0):5} {a0[0]:+.2f}±{a0[1]:.2f}c | real buys n {len(q):5} CLV {a[0]:+.2f}±{a[1]:.2f}c result {r[0]:+.2f}±{r[1]:.2f} | real sells into the bid n {len(m)} {am[0]:+.2f}±{am[1]:.2f}c")
    print('by group, model>1.25c, real buys in the next hour')
    for k,z in R[(R.ap>=1.25)&R.pa.notna()].drop_duplicates('cid').groupby(['grpn','mt']):
        if len(z)>40: e=100*(z.c-z.pa-fee(z.pa)); a=cse(e,z.ev); print(k,len(z),f"{a[0]:+.2f}±{a[1]:.2f}")
