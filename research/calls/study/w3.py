"""S4 step 3: two-week refits and the feature at every snapshot -> run/S/w4_*.npy"""
import os,sys,time,numpy as np,pandas as pd
sys.path.insert(0,'/home/user/work'); import w2
from w2 import *
LAM=1000.; E=np.arange(1785110400,1798174800,14*DAY); f='betas.npy'
if not os.path.exists(f):
    g=R.g.to_numpy(); Bt=[]
    for e in E:
        tr=np.flatnonzero(gs<e-6*3600); m=pd.Series(y[tr]).groupby(g[tr]).mean(); Bt.append(fit(tr,y[tr]-m.reindex(g[tr]).to_numpy(),w[tr],LAM,40).astype(np.float32))
    np.save(f,np.array(Bt)); say('fits',len(Bt))
Bt=np.load(f); T_=np.load('wt.npz'); cid=T_['cid'].astype(np.int64); wa=T_['w'].astype(np.int64); ts=T_['ts']; M=T_['med'][wa]; sq=lambda n:n/(np.abs(n)+M); dx=sq(T_['net'])-sq(T_['prev'])
g_=T_['g']; first=np.zeros(len(cid),bool); first[g_[:-1]]=True; dx=np.where(first,sq(T_['net']),dx)   # a wallet's first trade starts from nothing
k=np.searchsorted(E,ts,side='right')-1; ok=(k>=0)&(wa<nw); d1=np.zeros(len(cid)); d2=np.zeros(len(cid)); d1[ok]=Bt[k[ok],wa[ok]]*dx[ok]; d2[ok]=Bt[k[ok],wa[ok]+nw]*dx[ok]
o=np.lexsort((ts,cid)); cid=cid[o]; ts=ts[o]; c1=np.r_[0,np.cumsum(d1[o])]; c2=np.r_[0,np.cumsum(d2[o])]; say('contributions',np.std(d1))
m=pd.read_parquet('smk2.parquet'); I=np.load('S/i.npy').astype(np.int64); TT=np.load('S/t.npy'); c=m.cid.to_numpy(np.int64)[I]; N=int(max(cid.max(),c.max()))+2; LO=np.searchsorted(cid,np.arange(N)); HI=np.searchsorted(cid,np.arange(N),side='right')
@nb.njit(parallel=True)
def loc(c,t,ts,LO,HI):
    o=np.zeros(len(c),np.int64)
    for i in nb.prange(len(c)): lo,hi=LO[c[i]],HI[c[i]]; o[i]=lo+np.searchsorted(ts[lo:hi],t[i],side='right')
    return o
e=loc(c,TT,ts,LO,HI); a=LO[c]; save=lambda k,v:np.save(f'S/{k}.npy',np.asarray(v,np.float32)); S4={}
S4['w4_all']=c1[e]-c1[a]
for h,n in ((600,'10m'),(3600,'1h'),(10800,'3h'),(21600,'6h')): b=loc(c,TT-h,ts,LO,HI); S4['w4_'+n]=c1[e]-c1[b]; S4['w4n_'+n]=c2[e]-c2[b]
S4['w4_sum']=S4['w4_all']+S4['w4n_3h']
for q,v_ in S4.items(): save(q,v_)
# the same signal in the game's other markets
eg=m.e.to_numpy(np.int64)[I]*2_000_000_000+TT; u,iv=np.unique(eg,return_inverse=True); kd=m.kind.to_numpy()[I]; d=m.dirn.to_numpy()[I]; tot=kd==2
for q in ('w4_sum','w4_1h'): x=S4[q]; A_=np.bincount(iv,d*x); B_=np.bincount(iv,np.where(tot,x,0)); save('x_'+q,np.where(tot,B_[iv]-x,np.where(d!=0,d*(A_[iv]-d*x),0)))
say('features'); y_=100*(np.load('S/cm.npy')-(np.load('S/bid.npy')+np.load('S/ask.npy'))/2); g2=m.gs.to_numpy()[I]; s=(g2<CUT)&(np.abs(y_)<40)&(TT>=E[2])
for q in S4: print(q,'corr on older games %.4f'%np.corrcoef(S4[q][s],y_[s])[0,1])
