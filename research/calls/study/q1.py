"""What the makers who really bought at the bid got, while our call on that side was live: the middle case between first and last in line. Older games only."""
import sys; sys.path.insert(0,'/home/user/work')
import numba as nb; from g7 import *; from qsim import T,B,P,U,LO,HI
@nb.njit(parallel=True)
def tag(cs,st,en,tt,p,wait,life,T,B,LO,HI,out_p,out_k):
    """for each trade: the call (toward outcome 0) of the latest snapshot at least `wait` old and at most `life` old"""
    for a in nb.prange(len(cs)):
        c=cs[a]; k=st[a]
        for j in range(LO[c],HI[c]):
            while k<en[a] and tt[k]<=T[j]-wait: k+=1
            if k>st[a] and T[j]-tt[k-1]<=life+wait: out_p[j]=p[k-1]; out_k[j]=k-1
def makers(p,sel,wait=60,life=600):
    I=L('i')[sel].astype(np.int64); t=L('t')[sel]; ok=~np.isnan(p); I=I[ok]; t=t[ok]; q=p[ok].astype(np.float64); st=np.r_[0,np.flatnonzero(np.diff(I))+1]; en=np.r_[st[1:],len(I)]; cs=m.cid.to_numpy(np.int64)[I[st]]
    op=np.full(len(T),np.nan); ok_=np.full(len(T),-1,np.int64); tag(cs,st,en,t,q,wait,life,T,B,LO,HI,op,ok_); j=np.flatnonzero(~np.isnan(op)); mi=I[ok_[j]]
    # a trade at the bid: the maker bought outcome 0 at P; at the ask: the maker bought outcome 1 at 1-P
    side=np.where(B[j],0,1); call=np.where(B[j],op[j],-op[j]); price=np.where(B[j],P[j],1-P[j]); cm=pd.read_parquet('cm.parquet').set_index('cid').cm.reindex(m.cid).to_numpy()[mi]; c=np.where(B[j],cm,1-cm); pay=m.pay0.to_numpy(float)[mi]
    return pd.DataFrame(dict(cid=m.cid.to_numpy()[mi],ev=m.ev.to_numpy()[mi],sport=m.sport.to_numpy()[mi],mt=m.mt.to_numpy()[mi],side=side,call=call,price=price,c=c,pay=np.where(B[j],pay,1-pay),usd=U[j],ts=T[j]))
def wcse(v,w,g):
    v=np.asarray(v,float); w=np.asarray(w,float); a=(v*w).sum()/w.sum(); s=pd.Series((v-a)*w).groupby(np.asarray(g)).sum(); return a,np.sqrt((s**2).sum())/w.sum()
if __name__=='__main__':
    sel=sel2(); p=np.load('ab_all.npy'); M=makers(p,sel); say('trades with a call',len(M)); M['e']=100*(M.c-M.price); M=M[(M.price>.02)&(M.price<.98)]
    print('average maker, all trades: each trade %.2f, by dollars %.2f'%(M.e.mean(),(M.e*M.usd).sum()/M.usd.sum()))
    for a,b in ((-9,-1.5),(-1.5,-1),(-1,-.5),(-.5,0),(0,.5),(.5,1),(1,1.5),(1.5,2),(2,9)):
        z=M[(M.call>=a)&(M.call<b)]; cap=z.usd/np.maximum(z.groupby(['cid','side']).usd.transform('sum')/500,1); x=wcse(z.e,np.ones(len(z)),z.ev); y=wcse(z.e,cap,z.ev); won=wcse(100*(z.pay-z.price),cap,z.ev); k=z.groupby(['cid','side']).e.transform('size'); mm=wcse(z.e,1/k,z.ev)
        print(f"call {a:+} to {b:+}: trades {len(z):7} market sides {z.groupby(['cid','side']).ngroups:6} | each trade {x[0]:+.2f}±{x[1]:.2f} | by dollars, at most $500 a side {y[0]:+.2f}±{y[1]:.2f} (won {won[0]:+.2f}±{won[1]:.2f}) | each side once {mm[0]:+.2f}±{mm[1]:.2f}")
