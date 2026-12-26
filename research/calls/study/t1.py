"""The live rule (2.5 errors, strict tests) on every tail on Polymarket, same weeks, older games only; and the call as a filter on it."""
import sys,os; sys.path.insert(0,'/home/user/work/live'); sys.path.insert(0,'/home/user/work'); os.chdir('/home/user/work/run')
import numpy as np,pandas as pd,time; from eng import load,prep,run,LIVE; from g5 import cse
CUT=1793491200; t0=time.time(); P_=dict(LIVE,z=2.5)
def bets(check=False):
    f='livebets.parquet'
    if not os.path.exists(f): d=load('d_live18.parquet'); d=prep(d,P_); b=run(d,P_); b.to_parquet(f); print('built',len(b),round(time.time()-t0))
    b=pd.read_parquet(f); return b if check else b[b.gs<CUT].copy()
def attach(b,p,sel):
    """the call on the bet's side at the last snapshot before the order goes in (4 minutes after the scan), at most 40 minutes old"""
    m=pd.read_parquet('smk2.parquet'); I=np.load('S/i.npy',mmap_mode='r')[sel]; t=np.load('S/t.npy',mmap_mode='r')[sel]; ok=~np.isnan(p); q=pd.DataFrame(dict(cid=m.cid.to_numpy()[I[ok]].astype('int64'),t=t[ok].astype('int64'),p=p[ok].astype(float))).sort_values('t')
    b=b.copy(); b['td_']=(b['T']+240).astype('int64'); b['cid']=b.cid.astype('int64'); b=b.sort_values('td_'); b=pd.merge_asof(b,q,left_on='td_',right_on='t',by='cid',tolerance=2400,suffixes=('','_s')); b['call']=np.where(b.oi==0,b.p,-b.p); return b
def show(x,n):
    cm=pd.read_parquet('cm.parquet').set_index('cid').cm.reindex(x.cid).to_numpy(); c=np.where(x.oi==0,cm,1-cm); e=pd.Series(100*(c-x.bid),x.index); f=x[x.touch]; l=x[x.thru]; a=cse(e[f.index],f.ev); b=cse(e[l.index],l.ev); r=cse(100*(f.payout-f.bid),f.ev); s=cse(100*(l.payout-l.bid),l.ev); print(f"{n:34} bets {len(x):5} | first in line {len(f):5} {a[0]:+.2f}±{a[1]:.2f} (won {r[0]:+.2f}±{r[1]:.2f}) | last {len(l):5} {b[0]:+.2f}±{b[1]:.2f} (won {s[0]:+.2f}±{s[1]:.2f})",flush=True)
if __name__=='__main__':
    from g7 import sel2
    b=bets(); b=b[b['T']>=1788739200]; print('live rule bets on older games',len(b),'tails',b.w.nunique()); show(b,'live rule, every tail')
    b=attach(b,np.load('h1_A.npy'),sel2()); print('with a call',b.call.notna().mean())
    for a,c in ((-9,0),(0,.5),(.5,1),(1,9)): show(b[(b.call>=a)&(b.call<c)],f'call {a} to {c}')
    show(b[b.call.isna()],'no call')
    for th in (0,.25,.5,.75,1,1.25): show(b[b.call>=th],f'call >= {th}')
