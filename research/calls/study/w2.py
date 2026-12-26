"""S4 step 2: ridge over all wallets at once, walk-forward by two weeks; pick the ridge strength on older games only"""
import os,sys,time,numpy as np,pandas as pd,numba as nb,scipy.sparse as sp
os.chdir('/home/user/work/run'); CUT=1793491200; DAY=86400; t0=time.time(); say=lambda *a:print(*a,round(time.time()-t0,1),flush=True)
z=np.load('wrows.npz'); R=pd.read_parquet('wR.parquet'); ri,ci,v,v2=z['ri'],z['ci'],z['v'],z['v2']; nw=int(ci.max())+1; nr=len(R)
A=sp.csr_matrix((np.concatenate([v,v2]).astype(np.float32),(np.concatenate([ri,ri]),np.concatenate([ci,ci+nw]))),shape=(nr,2*nw)); say('matrix',A.shape,A.nnz)
import duckdb
c=duckdb.connect('b.db',read_only=True); k=c.execute("select cid,any_value(sport) sport,any_value(mt) mt,any_value(ev) ev from cat group by cid").df().set_index('cid'); R['g']=(k.sport.reindex(R.cid).astype(str)+k.mt.reindex(R.cid).astype(str)).to_numpy(); R['ev']=k.ev.reindex(R.cid).to_numpy()
@nb.njit(parallel=True)
def mv(ip,ix,d,x,o):
    for i in nb.prange(len(ip)-1):
        s=0.
        for j in range(ip[i],ip[i+1]): s+=d[j]*x[ix[j]]
        o[i]=s
    return o
def fit(tr,y,w,lam,it=60):
    X=A[tr]; s=np.sqrt(w).astype(np.float32); X=sp.diags(s)@X; X=X.tocsr(); Xt=X.T.tocsr(); b=(y*s).astype(np.float64); n=X.shape[1]; o1=np.empty(X.shape[0]); o2=np.empty(n)
    di=np.asarray(X.multiply(X).sum(0)).ravel()+lam; x=np.zeros(n); r=mv(Xt.indptr,Xt.indices,Xt.data,b,np.empty(n)); z_=r/di; p=z_.copy(); rz=r@z_; r0=rz
    for i in range(it):
        q=mv(Xt.indptr,Xt.indices,Xt.data,mv(X.indptr,X.indices,X.data,p,o1),o2)+lam*p; a=rz/(p@q); x+=a*p; r-=a*q; z_=r/di; n_=r@z_
        if n_<1e-7*r0: break
        p=z_+n_/rz*p; rz=n_
    return x
gs=R.gs.to_numpy(); t=R.t.to_numpy(); y=R.y.to_numpy(); w=(1/R.groupby('cid').t.transform('size')**.5).to_numpy()
if __name__=='__main__':
    E=np.arange(1785110400,CUT,28*DAY)   # tuning of the strength: four-week steps from Jul 27
    for lam in (30,100,300,1000):
        p=np.full(nr,np.nan)
        for e in E:
            tr=np.flatnonzero(gs<e-6*3600); te=np.flatnonzero((gs>=e)&(gs<e+28*DAY)&(gs<CUT)); m=pd.Series(y[tr]).groupby(R.g.to_numpy()[tr]).mean(); yc=y[tr]-m.reindex(R.g.to_numpy()[tr]).to_numpy(); b=fit(tr,yc,w[tr],lam); p[te]=mv(A.indptr,A.indices,A.data,b,np.empty(nr))[te]
        o=~np.isnan(p); d=R[o]; q=p[o]; hs=[f"{h}:{np.corrcoef(q[d.k==j],d.y[d.k==j])[0,1]:.3f}" for j,h in enumerate((36,24,12,6,3,1.5,.5))]; b1=(q*d.y).sum()/(q*q).sum(); top=np.abs(q)>np.quantile(np.abs(q),.95); say('lam',lam,'corr %.4f slope %.2f'%(np.corrcoef(q,d.y)[0,1],b1),'top 5%% drift %.2f'%(np.sign(q[top])*d.y[top]).mean(),hs)
