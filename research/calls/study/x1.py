"""Resting buys driven by the combined model, re-checked at every scan. Older games only (before Nov 1)."""
import os,sys,time,numpy as np,pandas as pd,numba as nb
os.chdir('/home/user/work/run'); sys.path.insert(0,'/home/user/sb-model/research/hourly'); sys.path.insert(0,'/home/user/work')
import qsim; from qsim import T,B,P,U,LO,HI
CUT=1793491200; t0=time.time()
@nb.njit(parallel=True)
def fills(cid,oi,t,b,end,T,B,P,U,LO,HI):
    """time a sell first trades at our price; time one trades below it; dollars sold at our price before that; time $q of sells have traded at our price (q=250,1000)"""
    n=len(cid); o=np.full((n,5),np.nan)
    for i in nb.prange(n):
        lo,hi=LO[cid[i]],HI[cid[i]]; j=lo+np.searchsorted(T[lo:hi],t[i],side='right'); v=0.
        while j<hi and T[j]<end[i]:
            p=P[j] if oi[i]==0 else 1-P[j]; s=B[j] if oi[i]==0 else not B[j]
            if (s and p<=b[i]+1e-4) or p<b[i]-1e-4:
                if np.isnan(o[i,0]): o[i,0]=T[j]
                v+=U[j]
                if v>=250 and np.isnan(o[i,3]): o[i,3]=T[j]
                if v>=1000 and np.isnan(o[i,4]): o[i,4]=T[j]
            if p<b[i]-1e-4:
                o[i,1]=T[j]
                if np.isnan(o[i,3]): o[i,3]=T[j]
                if np.isnan(o[i,4]): o[i,4]=T[j]
                break
            j+=1
        o[i,2]=v
    return o
def F(cid,oi,t,b,end): return fills(np.asarray(cid,np.int64),np.asarray(oi,np.int64),np.asarray(t,np.int64),np.asarray(b,float),np.asarray(end,np.int64),T,B,P,U,LO,HI)
def cse(v,g):
    v=np.asarray(v,float); 
    if len(v)<5: return np.nan,np.nan
    m=v.mean(); s=pd.Series(v-m).groupby(np.asarray(g)).sum(); return m,np.sqrt((s**2).sum())/len(v)
def prep(R,pcol):
    R=R[R[pcol].notna()].sort_values(['cid','t']).reset_index(drop=True); p=R[pcol].to_numpy(); oi=(p<0).astype(np.int64); R['oi']=oi; R['ap']=np.abs(p)
    R['b']=np.round(np.where(oi==0,R.bid,1-R.ask),4); R['a']=np.round(np.where(oi==0,R.ask,1-R.bid),4); R['c']=np.where(oi==0,R.cm,1-R.cm); R['pay']=np.where(oi==0,R.pay0,1-R.pay0)
    nx=np.where(R.cid.shift(-1)==R.cid,R.t.shift(-1),R.gs).astype(np.int64); R['nx']=nx
    # a scan that saw no fresh price still leaves the order for at most 5 hours
    return R
def stat(x,ft):
    a=cse(100*(x.c-x.b),x.ev); r=(x.pay/x.b-1).mean(); return f"n {len(x):5} CLV {a[0]:+.2f}±{a[1]:.2f}c ROI {100*r:+.1f}%"
if __name__=='__main__':
    import m1
    R=m1.load(); X,g=m1.feats(R); R['grpn']=g; R=R.merge(pd.read_parquet('p_tune.parquet'),on=['cid','t']); R=prep(R,'p_all')
    fi=F(R.cid,R.oi,R.t,R.b,R.nx); fe=F(R.cid,R.oi,R.t,R.b,R.gs); 
    for k,j in (('touch',0),('thru',1),('q250',3),('q1000',4)): R['i_'+k]=~np.isnan(fi[:,j]); R['e_'+k]=~np.isnan(fe[:,j])
    R.to_parquet('x1.parquet'); print(len(R),time.time()-t0)
    for th in (0,.5,1,1.5,2):
        z=R[R.ap>=th]
        one=z.drop_duplicates('cid')   # placed at the first signal and left until the start
        print(f'model > {th}c | markets {len(one)}')
        print('   left until the start : '+' | '.join(f"{k} {stat(one[one['e_'+k]],k)}" for k in ('touch','q250','q1000','thru')))
        print('   re-checked each scan : '+' | '.join(f"{k} {stat(z[z['i_'+k]].drop_duplicates('cid'),k)}" for k in ('touch','q250','q1000','thru')))
        un=one[~one.e_thru]; print('   unfilled(thru)', stat(un,'x'))
