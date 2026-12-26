"""The same calls used the way the live model works: only at the 18 scans a day, order placed 4 minutes later and left until the next scan (or the start)."""
import sys,datetime as dt; sys.path.insert(0,'/home/user/work')
from g7 import *; from g5 import nxt,T,B,P,LO,HI
from zoneinfo import ZoneInfo
TZ=ZoneInfo('America/Toronto'); SL=[(2,41),(6,41)]+[(h,50) for h in range(7,22)]+[(22,41)]; D0=dt.date(2026,7,26)
SC=np.array(sorted(int(dt.datetime(d.year,d.month,d.day,h,mi,tzinfo=TZ).timestamp()) for d in (D0+dt.timedelta(days=i) for i in range(153)) for h,mi in SL),np.int64); SG=SC-SC%600
def scans(p,sel,wait=240,life=None):
    t=L('t')[sel]; k=np.isin(t,SG)&~np.isnan(p); q=np.where(k,p,np.nan); D=frame(q,sel,60,60); j=np.searchsorted(SG,D.t.to_numpy()); nx=SG[np.minimum(j+1,len(SG)-1)]; end=np.minimum(nx+wait,D.gs.to_numpy()); 
    if life: end=np.minimum(end,D.t.to_numpy()+life)
    r=nxt(D.cid.to_numpy(np.int64),D.oi.to_numpy(np.int64),(D.t+wait).to_numpy(np.int64),end.astype(np.int64),D.b.to_numpy(),T,B,P,LO,HI)
    for i,n in enumerate(('pa','ta','pb','tb','tthru','ttouch')): D[n]=r[:,i]
    return D
def line(z,name):
    f=z[z.ttouch.notna()].drop_duplicates(['cid']); l=z[z.tthru.notna()].drop_duplicates(['cid']); r=z[z.pa.notna()&(z.pa<=z.a+.0101)].drop_duplicates(['cid']); one=z.drop_duplicates('cid')
    a=cse(100*(f.c-f.b),f.ev); aw=cse(100*(f.pay-f.b),f.ev); b=cse(100*(l.c-l.b),l.ev); bw=cse(100*(l.pay-l.b),l.ev); d=cse(100*(r.c-r.pa-fee(r.pa)),r.ev); o=cse(100*(one.c-one['mid']),one.ev)
    print(f"{name:20} mk {len(one):5} drift {o[0]:+.2f} | first {len(f):5} {a[0]:+.2f}±{a[1]:.2f} (won {aw[0]:+.2f}±{aw[1]:.2f}) | last {len(l):5} {b[0]:+.2f}±{b[1]:.2f} (won {bw[0]:+.2f}±{bw[1]:.2f}) | take {len(r):5} {d[0]:+.2f}±{d[1]:.2f}",flush=True)
if __name__=='__main__':
    sel=sel2(); p=np.load('ab_all.npy'); D=scans(p,sel); print(len(D),'scan rows',D.cid.nunique(),'markets')
    for th in (.5,1,1.5,2,2.5): line(D[D.ap>=th],f'call>{th}c')
    print('order cancelled after an hour'); D1=scans(p,sel,life=3600+240)
    for th in (1,1.5,2): line(D1[D1.ap>=th],f'call>{th}c')
    print('by our price against our fair (fair - bid)'); D['e']=100*(D.fair-D.b)
    for th in (1,1.5,2,2.5,3): line(D[D.e>=th],f'fair-bid>{th}c')
