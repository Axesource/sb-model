"""Bid at our own fair price less a margin (not at the market's best bid). Older games only.
Fill rule: a sell below our price; or at our price when our bid was better than the market's best (nobody ahead of us)."""
import os,sys,time,numpy as np,pandas as pd,numba as nb
os.chdir('/home/user/work/run'); sys.path.insert(0,'/home/user/work')
from x1 import T,B,P,U,LO,HI,cse
CUT=1793491200; t0=time.time()
@nb.njit(parallel=True)
def fill1(cid,oi,t,b,front,end,T,B,P,LO,HI):
    n=len(cid); o=np.full(n,np.nan)
    for i in nb.prange(n):
        if not b[i]>0: continue
        lo,hi=LO[cid[i]],HI[cid[i]]; j=lo+np.searchsorted(T[lo:hi],t[i],side='right')
        while j<hi and T[j]<end[i]:
            p=P[j] if oi[i]==0 else 1-P[j]; s=B[j] if oi[i]==0 else not B[j]
            if p<b[i]-1e-4 or (front[i] and s and p<=b[i]+1e-4): o[i]=T[j]; break
            j+=1
    return o
def bids(R,p,m,maxabove=.03):
    """long table: for each row and side the price we would bid"""
    out=[]
    for oi in (0,1):
        mid=R.mid if oi==0 else 1-R.mid; bb=np.round(R.bid if oi==0 else 1-R.ask,4); aa=np.round(R.ask if oi==0 else 1-R.bid,4); fair=mid+(p if oi==0 else -p)/100
        tick=np.where((fair<.04)|(fair>.96),.001,.01); b=np.floor((fair-m/100)/tick+1e-6)*tick; b=np.minimum(b,aa-tick); b=np.round(b,4)
        out.append(pd.DataFrame(dict(cid=R.cid,t=R.t,nx=R.nx,ev=R.ev,oi=oi,b=b,bb=bb,aa=aa,fair=fair,c=R.cm if oi==0 else 1-R.cm,pay=R.pay0 if oi==0 else 1-R.pay0,grpn=R.grpn,mt=R.mt,h=R.h,vol=R.vol)))
    z=pd.concat(out,ignore_index=True); z['front']=z.b>z.bb+1e-6; return z
if __name__=='__main__':
    R=pd.read_parquet('x1.parquet').drop(columns=['b','a','c','pay','oi'],errors='ignore'); print(len(R),time.time()-t0)
    for m in (0,.5,1,1.5,2,3,4):
        z=bids(R,R.p_all.to_numpy(),m); 
        for where,zz in (('at or above best bid',z[z.b>=z.bb-1e-6]),('above best bid',z[z.front]),('1-2c below',z[(z.b<z.bb-1e-6)&(z.b>=z.bb-.021)])):
            if len(zz)<50: continue
            f=fill1(zz.cid.to_numpy(np.int64),zz.oi.to_numpy(np.int64),zz.t.to_numpy(np.int64),zz.b.to_numpy(float),zz.front.to_numpy(),zz.nx.to_numpy(np.int64),T,B,P,LO,HI)
            q=zz[~np.isnan(f)].sort_values('t').drop_duplicates(['cid','oi']); a=cse(100*(q.c-q.b),q.ev); r=cse(100*(q.pay-q.b),q.ev); print(f"margin {m}c {where:21} orders {len(zz):6} fills {len(q):6} CLV {a[0]:+.2f}±{a[1]:.2f}c  result {r[0]:+.2f}±{r[1]:.2f}c a share")
    print(time.time()-t0)
