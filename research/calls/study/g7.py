"""What each new signal adds (older games only, walk-forward)."""
import sys; sys.path.insert(0,'/home/user/work')
import g4; from g4 import *; from g5 import frame,cse,fee
S4C=['w4_all','w4_sum','w4_10m','w4_1h','w4_3h','w4_6h','w4n_1h','w4n_3h','x_w4_sum','x_w4_1h']
def sel2(check=False):
    s=base_sel(check); return s[np.load('S/v_all.npy',mmap_mode='r')[s]>np.log1p(300)]
def tab(sel): 
    X,I,t,gs,mid,g=table(sel); X=X.drop(columns=['ew'])
    for k in S4C: X[k]=L(k)[sel]
    return X,I,t,gs,mid,g
MK=BASE+['mid','spr','h','hod','grp','mt','ln','kind','dirn','order']; S1=FL+XF; S2=['g2','rn']; S3=SIB+['g3','g3s']
def score(p,sel,n=120000):
    o=np.flatnonzero(~np.isnan(p)); y=np.clip(100*(L('cm')[sel]-(L('bid')[sel]+L('ask')[sel])/2),-12,12); c=np.corrcoef(p[o],y[o])[0,1]; q=np.full(len(p),np.nan); top=o[np.argsort(-np.abs(p[o]))[:n]]; q[top]=p[top]; D=frame(q,sel); one=D.drop_duplicates(['cid','oi']); f=D[D.ttouch.notna()].drop_duplicates(['cid','oi']); l=D[D.tthru.notna()].drop_duplicates(['cid','oi']); r=D[D.pa.notna()&(D.pa<=D.a+.0101)].drop_duplicates(['cid','oi'])
    a=cse(100*(one.c-one['mid']),one.ev); b=cse(100*(f.c-f.b),f.ev); d=cse(100*(l.c-l.b),l.ev); e=cse(100*(r.c-r.pa-fee(r.pa)),r.ev)
    return f"corr {c:.4f} | top {n//1000}k: mk {len(one)} drift {a[0]:+.2f}±{a[1]:.2f} first {len(f)} {b[0]:+.2f}±{b[1]:.2f} last {len(l)} {d[0]:+.2f}±{d[1]:.2f} take {len(r)} {e[0]:+.2f}±{e[1]:.2f}"
if __name__=='__main__':
    sel=sel2(); X,I,t,gs,mid,g=tab(sel); y=np.clip(100*(L('cm')[sel]-mid),-12,12); say('table',X.shape); start=1788739200
    sets={'market only':MK,'+all bettors flow':MK+S1,'+ratings':MK+S2,'+other markets':MK+S3,'+joint wallet weights':MK+S4C,'all but flow':MK+S2+S3+S4C,'all but ratings':MK+S1+S3+S4C,'all but other markets':MK+S1+S2+S4C,'all but joint weights':MK+S1+S2+S3,'all':MK+S1+S2+S3+S4C}
    for k in (sys.argv[1:] or sets): p,_=wf(X,y,gs,t,I,start,CUT,sets[k],rounds=200,frac=.15); np.save('ab_'+k.replace(' ','_')+'.npy',p); print(f"{k:24}",score(p,sel),round(time.time()-t0),flush=True)
