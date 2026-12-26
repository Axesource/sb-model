"""The one look at Nov 1 to Dec 24, idea by idea, beside Sep 7 to Oct 31. usage: chk.py <section>..."""
import sys; sys.path.insert(0,'/home/user/work'); sys.path.insert(0,'/home/user/work/live')
from g7 import *; from g5 import nxt,T,B,P,LO,HI,frame,cse,fee; from g8 import scans; import q1,t1
sel=np.load('F_sel.npy'); LIM=1798174800
def P_(k): return np.load(f'F_{k}.npy')
def diff(a,ae,b,be):
    """mean of a less mean of b, errors by game over both"""
    a,b=np.asarray(a,float),np.asarray(b,float); ma,mb=a.mean(),b.mean(); s=pd.concat([pd.Series((a-ma)/len(a),index=np.asarray(ae)),pd.Series(-(b-mb)/len(b),index=np.asarray(be))]).groupby(level=0).sum(); return ma-mb,np.sqrt((s**2).sum())
per=lambda D,k:D[D.gs<CUT] if k=='older' else D[(D.gs>=CUT)&(D.gs<LIM)]
_c=cse
def cse(v,g):
    v=np.asarray(v,float); g=np.asarray(g); o=~np.isnan(v); return _c(v[o],g[o])
f2=lambda x:f"{x[0]:+.2f}±{x[1]:.2f}"
def fl(z,key):
    f=z[z.ttouch.notna()].drop_duplicates(key); l=z[z.tthru.notna()].drop_duplicates(key); return f,l
def cents(x): return 100*(x.c-x.b)
def won(x): return 100*(x.pay-x.b)
def sig():
    m_=m; I=L('i')[sel].astype(np.int64); gs=m_.gs.to_numpy()[I]; y=np.clip(100*(L('cm')[sel]-(L('bid')[sel]+L('ask')[sel])/2),-12,12); a=P_('all_lite'); ev=m_.ev.to_numpy()
    for k in ('older','newer'):
        o=~np.isnan(a)&((gs<CUT) if k=='older' else (gs>=CUT)); n=np.bincount(I[o],minlength=len(m_)); print(k,'rows',o.sum(),'markets',(n>0).sum(),'corr of the call with the move: final %.4f'%np.corrcoef(P_('all')[o],y[o])[0,1],'lite %.4f'%np.corrcoef(a[o],y[o])[0,1])
        for nm,v in (('every bettor\'s flow','noflow'),('joint weights','nojoint'),('the game\'s other markets','noother'),('ratings','noratings'),('all four (market only)','market')):
            q=P_(v); d=(y-q)**2-(y-a)**2; dm=np.bincount(I[o],d[o],len(m_))[n>0]/n[n>0]; e=ev[n>0]; r=cse(dm,e); print(f"   without {nm:28} corr {np.corrcoef(q[o],y[o])[0,1]:.4f} | error added per market {r[0]:+.4f}±{r[1]:.4f} (t {r[0]/r[1]:+.1f})",flush=True)
def buys():
    p=P_('all'); S=scans(p,sel); D=frame(p,sel); lb=t1.bets(True); lb=lb[(lb['T']>=1788739200)&(lb['T']<LIM)]; cm=pd.read_parquet('cm.parquet').set_index('cid').cm.reindex(lb.cid).to_numpy(); lb['c']=np.where(lb.oi==0,cm,1-cm); lb['b']=lb.bid; lb['pay']=lb.payout; S.to_parquet('F_S.parquet'); D.to_parquet('F_D.parquet')
    ps=np.where(np.isin(L('t')[sel],__import__('g8').SG),p,np.nan); MS=q1.makers(ps,sel,240,3600); MD=q1.makers(p,sel,60,600); 
    for M in (MS,MD): M['e']=100*(M.c-M.price)
    gsm=m.set_index('cid').gs
    for k in ('older','newer'):
        b=per(lb,k); f0,l0=b[b.touch],b[b.thru]; wk=(8 if k=='older' else 7.7); print(f"== {k}\nlive rule, every tail          bets {len(b):5} | first {len(f0):5} {f2(cse(cents(f0),f0.ev))} (won {f2(cse(won(f0),f0.ev))}) | last {len(l0):5} {f2(cse(cents(l0),l0.ev))} (won {f2(cse(won(l0),l0.ev))})")
        for nm,Z,key,M in (('scans',S,['cid'],MS),('10 min',D,['cid','oi'],MD)):
            for th in (.5,1,1.5,2):
                z=per(Z,k); z=z[z.ap>=th]; f,l=fl(z,key); g_=gsm.reindex(M.cid).to_numpy(); w=M[(M.call>=th)&((g_<CUT) if k=='older' else (g_>=CUT))&(M.price>.02)&(M.price<.98)]; cap=w.usd/np.maximum(w.groupby(['cid','side']).usd.transform('sum')/500,1); r=q1.wcse(w.e,cap,w.ev); o_=w.pay.notna().to_numpy(); rw=q1.wcse(100*(w.pay-w.price)[o_],np.asarray(cap)[o_],w.ev[o_])
                s=f"call>={th}c {nm:7}               sides {z.groupby(key).ngroups:5} | first {len(f):5} {f2(cse(cents(f),f.ev))} (won {f2(cse(won(f),f.ev))}) | last {len(l):5} {f2(cse(cents(l),l.ev))} (won {f2(cse(won(l),l.ev))}) | real buyers {f2(r)} (won {f2(rw)})"
                if th==1: s+=f"\n      less the live rule: first {f2(diff(cents(f),f.ev,cents(f0),f0.ev))}, last {f2(diff(cents(l),l.ev,cents(l0),l0.ev))}"
                print(s,flush=True)
def filt():
    p=P_('all'); lb=t1.bets(True); lb=lb[(lb['T']>=1788739200)&(lb['T']<LIM)]; lb=t1.attach(lb,p,sel); cm=pd.read_parquet('cm.parquet').set_index('cid').cm.reindex(lb.cid).to_numpy(); lb['c']=np.where(lb.oi==0,cm,1-cm); lb['b']=lb.bid; lb['pay']=lb.payout; lb.to_parquet('F_lb.parquet')
    for k in ('older','newer'):
        b=per(lb,k); print('==',k,'bets',len(b),'with a call %.0f%%'%(100*b.call.notna().mean()))
        for a,c in ((-9,0),(0,.5),(.5,1),(1,9)):
            z=b[(b.call>=a)&(b.call<c)]; f,l=z[z.touch],z[z.thru]; print(f"call {a} to {c}: bets {len(z):4} | first {len(f):4} {f2(cse(cents(f),f.ev))} (won {f2(cse(won(f),f.ev))}) | last {len(l):4} {f2(cse(cents(l),l.ev))}")
        h=b[b.call.notna()]; f=h[h.touch]; l=h[h.thru]
        for nm,q in (('idea 7: call>=1 less the rest',lambda x:x.call>=1),('idea 8: call<0 less the rest',lambda x:x.call<0)): print(f"   {nm}: first {f2(diff(cents(f[q(f)]),f[q(f)].ev,cents(f[~q(f)]),f[~q(f)].ev))} | last {f2(diff(cents(l[q(l)]),l[q(l)].ev,cents(l[~q(l)]),l[~q(l)].ev))}",flush=True)
def take():
    D=pd.read_parquet('F_D.parquet')
    for k in ('older','newer'):
        d=per(D,k)
        for th in (0,.5,1):
            z=d[d['take']>=th]; q=z[z.pa.notna()&(z.pa<=z.a+.0101)].drop_duplicates(['cid','oi']); print(k,f"idea 10: call beats ask+fee by {th}c: sides {z.groupby(['cid','oi']).ngroups} | bought {len(q)} {f2(cse(100*(q.c-q.pa-fee(q.pa)),q.ev))} (won {f2(cse(100*(q.pay-q.pa-fee(q.pa)),q.ev))})",flush=True)
def slate():
    X,I,t,gs,mid,g=tab(sel); y=np.clip(100*(L('cm')[sel]-mid),-12,12); r=y-P_('all'); s=pd.Categorical(m.sport).codes[I].astype(np.int64); sp=m.sport.astype(str).to_numpy()[I]; e=m.e.to_numpy(np.int64)[I]; v=X['mom_3h'].to_numpy(); j=np.flatnonzero((X.kind.to_numpy()==2)); key=s[j]*4_000_000_000+t[j]; u,iv=np.unique(key,return_inverse=True); ek=np.unique(np.stack([iv,e[j]]),axis=1,return_inverse=True)[1]; n=ek.max()+1; es=np.bincount(ek,v[j],n)/np.bincount(ek,minlength=n); eg=np.zeros(n,int); eg[ek]=iv; S=np.bincount(eg,es,len(u)); N=np.bincount(eg,minlength=len(u)); x=np.full(len(t),np.nan); nn=N[iv]-1; x[j]=np.where(nn>=2,(S[iv]-es[ek])/np.maximum(nn,1),np.nan); cl=s*4_000_000_000+t//86400
    for k in ('older','newer'):
        for q in (['nfl','nba'],['nfl'],['nba'],['mlb','cfb','nhl','wnba','cbb']):
            o=np.isin(sp,q)&~np.isnan(x)&~np.isnan(r)&((gs<CUT) if k=='older' else (gs>=CUT)); 
            if o.sum()<500: continue
            z=x[o]-x[o].mean(); b=(z*r[o]).sum()/(z*z).sum(); res=pd.Series(z*(r[o]-r[o].mean()-b*z)).groupby(cl[o]).sum(); print(k,'idea 11 totals',q,'n',o.sum(),'days',len(np.unique(t[o]//86400)),f"slope {b:+.3f}±{np.sqrt((res**2).sum())/(z*z).sum():.3f}",flush=True)
if __name__=='__main__':
    for a in sys.argv[1:]: globals()[a](); say(a)
