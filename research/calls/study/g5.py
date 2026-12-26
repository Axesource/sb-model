"""Score snapshot calls at prices that really traded: taking the ask, first in line at the bid, last in line at the bid. Older games only."""
import os,sys,time,numpy as np,pandas as pd,numba as nb
os.chdir('/home/user/work/run'); sys.path.insert(0,'/home/user/work'); sys.path.insert(0,'/home/user/sb-model/research/hourly')
from qsim import T,B,P,U,LO,HI
CUT=1793491200
@nb.njit(parallel=True)
def nxt(c,oi,t0,t1,b,T,B,P,LO,HI):
    """0 price, 1 time of the first buy of our side; 2 price, 3 time of the first sell of it; 4 time a trade first goes below b; 5 time a sell first trades at b or lower"""
    n=len(c); o=np.full((n,6),np.nan)
    for i in nb.prange(n):
        lo,hi=LO[c[i]],HI[c[i]]; j=lo+np.searchsorted(T[lo:hi],t0[i],side='right')
        while j<hi and T[j]<t1[i]:
            p=P[j] if oi[i]==0 else 1-P[j]; s=B[j] if oi[i]==0 else not B[j]
            if (not s) and np.isnan(o[i,0]): o[i,0]=p; o[i,1]=T[j]
            if s and np.isnan(o[i,2]): o[i,2]=p; o[i,3]=T[j]
            if s and p<=b[i]+1e-4 and np.isnan(o[i,5]): o[i,5]=T[j]
            if p<b[i]-1e-4: o[i,4]=T[j]; break
            j+=1
    return o
def cse(v,g):
    v=np.asarray(v,float); 
    if len(v)<8: return np.nan,np.nan
    q=v.mean(); s=pd.Series(v-q).groupby(np.asarray(g)).sum(); return q,np.sqrt((s**2).sum())/len(v)
fee=lambda p:.05*p*(1-p)
def frame(p,sel,wait=60,win=600):
    L=lambda k:np.load(f'S/{k}.npy',mmap_mode='r'); m=pd.read_parquet('smk2.parquet'); I=L('i')[sel]; t=L('t')[sel]; bid,ask=np.round(L('bid')[sel].astype(float),4),np.round(L('ask')[sel].astype(float),4); cm=L('cm')[sel].astype(float); k=~np.isnan(p); 
    D=pd.DataFrame(dict(I=I,t=t,p=p,bid=bid,ask=ask,cm=cm))[k].reset_index(drop=True); oi=(D.p<0).astype(int).to_numpy(); D['oi']=oi; D['ap']=D.p.abs(); D['b']=np.where(oi==0,D.bid,1-D.ask).round(4); D['a']=np.where(oi==0,D.ask,1-D.bid).round(4); D['c']=np.where(oi==0,D.cm,1-D.cm)
    for q in ('cid','ev','sport','mt','gs','kind'): D[q]=m[q].to_numpy()[D.I]
    pay=m.pay0.to_numpy(float)[D.I]; D['pay']=np.where(oi==0,pay,1-pay); D['mid']=(D.a+D.b)/2; D['fair']=D['mid']+D.ap/100; D['take']=100*(D.fair-D.a-fee(D.a))
    r=nxt(D.cid.to_numpy(np.int64),oi.astype(np.int64),(D.t+wait).to_numpy(np.int64),np.minimum(D.t+win+wait,D.gs).to_numpy(np.int64),D.b.to_numpy(),T,B,P,LO,HI)
    for j,q in enumerate(('pa','ta','pb','tb','tthru','ttouch')): D[q]=r[:,j]
    return D
def show(D,cond,name):
    z=D[cond]; one=z.drop_duplicates(['cid','oi']); e=cse(100*(one.c-one['mid']),one.ev); s=f"{name:26} mk {len(one):5} drift {e[0]:+.2f}±{e[1]:.2f}"
    q=one; a=cse(100*(q.c-q.a-fee(q.a)),q.ev); s+=f" | quoted ask {a[0]:+.2f}±{a[1]:.2f}"
    q=z[z.pa.notna()&(z.pa<=z.a+.0101)].drop_duplicates(['cid','oi']); a=cse(100*(q.c-q.pa-fee(q.pa)),q.ev); r=cse(100*(q.pay-q.pa-fee(q.pa)),q.ev); s+=f" | real buys {len(q):5} {a[0]:+.2f}±{a[1]:.2f} won {r[0]:+.2f}±{r[1]:.2f}"
    q=z[z.ttouch.notna()].drop_duplicates(['cid','oi']); a=cse(100*(q.c-q.b),q.ev); s+=f" | first in line {len(q):5} {a[0]:+.2f}±{a[1]:.2f}"
    q=z[z.tthru.notna()].drop_duplicates(['cid','oi']); a=cse(100*(q.c-q.b),q.ev); s+=f" | last {len(q):5} {a[0]:+.2f}±{a[1]:.2f}"; print(s,flush=True)
if __name__=='__main__':
    t0=time.time(); p=np.load('S_p.npy'); sel=np.load('S_sel.npy'); D=frame(p,sel); D.to_parquet('g5.parquet'); print(len(D),time.time()-t0)
    fresh=(D.a-D.b<=.0605); print('by size of the call'); 
    for th in (.5,1,1.5,2,2.5,3,4): show(D,D.ap>=th,f'call>{th}c')
    print('by expected gain after buying at the ask with the fee')
    for th in (-1,-.5,0,.5,1,1.5,2): show(D,D['take']>=th,f'take gain>{th}c')
    ESP=['cs2','lol','dota2','val','hok','mlbb','ow','sc2']; D['g']=np.where(D.sport.isin(ESP),'esp',np.where(D.kind==4,'soc',np.where(D.sport.isin(['atp','wta','itf','utr']),'ten',D.sport.astype(str))))
    print('take gain>0, by group'); 
    for k,ix in D[D['take']>0].groupby(['g','mt']).groups.items():
        if D.loc[ix].cid.nunique()>60: show(D.loc[ix],np.ones(len(ix),bool),' '.join(k))
