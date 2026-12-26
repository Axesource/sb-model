"""S4: every wallet gets one weight, all fitted together (ridge), so a copycat doesn't share the credit of the bettor it copies.
Rows: a market at 7 times before its start. Columns: wallets. Value: the wallet's net position in units of its usual stake, squashed to +-1. Target: close - mid.
Step 1: sorted trades with squashed positions -> run/wt.npz; training rows -> run/wrows.npz"""
import os,sys,time,numpy as np,pandas as pd,numba as nb,duckdb
os.chdir('/home/user/work/run'); sys.path.insert(0,'/home/user/work'); t0=time.time(); say=lambda *a:print(*a,round(time.time()-t0,1),flush=True)
c=duckdb.connect('b.db',read_only=True); c.execute("set threads=4; set memory_limit='9GB'; set temp_directory='/home/user/work/run/tmp'")
r=c.execute("""select f.cid,f.w,f.seq,f.ts,f.tk::tinyint tk,(case when f.buy=(f.oi=0) then 1 else -1 end)*f.usdc::float x from f join (select cid from closes where vol>=300) k using(cid) order by f.cid,f.w,f.seq""").fetchnumpy(); say('trades',len(r['cid']))
cid=r['cid'].astype(np.int32); w=r['w'].astype(np.int32); ts=r['ts'].astype(np.int64); x=r['x'].astype(np.float64); seq=r['seq'].astype(np.int64)
# usual stake: the median size of the wallet's net positions, from its own markets (a scale only, not a result)
g=np.r_[0,np.flatnonzero((np.diff(cid)!=0)|(np.diff(w)!=0))+1,len(cid)]
@nb.njit
def nets(g,x):
    o=np.zeros(len(g)-1); net=np.empty(len(x))
    for a in range(len(g)-1):
        s=0.; mx=0.
        for i in range(g[a],g[a+1]): s+=x[i]; net[i]=s; mx=max(mx,abs(s))
        o[a]=mx
    return o,net
mx,net=nets(g,x); gw=w[g[:-1]]; med=pd.Series(mx).groupby(gw).median(); nw=int(w.max())+1; M=np.full(nw,50.); M[med.index]=np.maximum(med.to_numpy(),10); say('positions',len(gw))
np.savez('wt.npz',cid=cid,w=w,seq=seq,ts=ts,net=net,prev=net-x,med=M,g=g)
sys.path.insert(0,'/home/user/sb-model/research/hourly')
import qsim
from g2q import quote
cl=c.execute("select cid,gs from closes").df().set_index('cid').gs; cm=pd.read_parquet('cm.parquet').set_index('cid').cm; N=int(max(cid.max(),cl.index.max()))+1; GS=np.zeros(N,np.int64); GS[cl.index]=cl.to_numpy(); CM=np.full(N,np.nan); CM[cm.index]=cm.to_numpy()
H=np.array([36,24,12,6,3,1.5,.5]); u=np.unique(cid); rows=[]
for k,h in enumerate(H):
    t=(GS[u]-h*3600).astype(np.int64); q=quote(u.astype(np.int64),t,qsim.T,qsim.B,qsim.P,qsim.LO,qsim.HI); mid=(q[:,0]+q[:,1])/2; ok=(q[:,2]<14400)&(q[:,3]<14400)&(q[:,1]-q[:,0]<.08)&(mid>.04)&(mid<.96); rows.append(pd.DataFrame(dict(cid=u[ok],k=k,t=t[ok],mid=mid[ok])))
R=pd.concat(rows).sort_values(['cid','t']).reset_index(drop=True); R['y']=np.clip(100*(CM[R.cid]-R.mid),-12,12); R['gs']=GS[R.cid]; R=R[R.y.notna()].reset_index(drop=True); say('rows',len(R))
rs=np.searchsorted(R.cid.to_numpy(),np.arange(N)); re=np.searchsorted(R.cid.to_numpy(),np.arange(N),side='right'); rt=R.t.to_numpy()
@nb.njit
def nz(g,cid,w,ts,net,M,rs,re,rt,cap,win):
    ri=np.empty(cap,np.int32); ci=np.empty(cap,np.int32); v=np.empty(cap,np.float32); v2=np.empty(cap,np.float32); k=0
    for a in range(len(g)-1):
        c=cid[g[a]]; wa=w[g[a]]; m=M[wa]; j=g[a]; j2=g[a]
        for r in range(rs[c],re[c]):
            while j<g[a+1] and ts[j]<=rt[r]: j+=1
            while j2<g[a+1] and ts[j2]<=rt[r]-win: j2+=1
            if j>g[a]:
                s=net[j-1]; o=net[j2-1] if j2>g[a] else 0.; f=s/(abs(s)+m); f2=f-o/(abs(o)+m)
                if abs(f)>.02 or abs(f2)>.02: ri[k]=r; ci[k]=wa; v[k]=f; v2[k]=f2; k+=1
    return ri[:k],ci[:k],v[:k],v2[:k]
ri,ci,v,v2=nz(g,cid,w,ts,net,M,rs,re,rt,60_000_000,3*3600); say('nonzeros',len(ri)); np.savez('wrows.npz',ri=ri,ci=ci,v=v,v2=v2); R.to_parquet('wR.parquet')
