"""Fewer bet scans: every set of the 18 times live from Dec 26 to 30, over the 90 days (Hasan, Dec 30: "Cut bet scans and only
keep the necessary and good times"). After p04.py now18 d_now18.parquet (run.sh). It leaves the injury reports out."""
import csv,duckdb,numba as nb
from eng import *
from var import gain
P={**LIVE,'z':2.5}; PICK=[2,6,9,12,14,18,22]; ENDING={'nfl','cfb','mlb'}      # ENDING: seasons over or nearly so
D=load('d_now18.parquet'); D['nonews']=False; HRS=sorted(D.hour.unique()); n=len(HRS); ALL18=(1<<n)-1
W=duckdb.connect('b.db',read_only=True).sql('select * from wal').df(); I=set(W[W.wallet.isin(tracked())].w)
ROWS={'tracked':prep(D[D.w.isin(I)],P),'every wallet':prep(D,P)}
bits=lambda hs:sum(1<<HRS.index(h) for h in hs)
clock=lambda m:', '.join(f"{(h-1)%12+1}:{41 if h in(2,6,22) else 50} {'AM' if h<12 else 'PM'}" for i,h in enumerate(HRS) if m>>i&1)
def sides(d):
    """every side at every scan where it passes the rules, in time order"""
    fair,_,kelly,f=checks(d,P); bad=np.any([np.asarray(v,bool) for v in f.values()],axis=0)
    x=d[~bad].assign(fair=fair[~bad],kelly=np.minimum(kelly[~bad],P['cap']))
    x=x.sort_values(['T','tid','fair','rn'],ascending=[True,True,True,False]).drop_duplicates(['T','tid']).sort_values(['tid','T'])
    return x.assign(h=x.hour.map({h:i for i,h in enumerate(HRS)}),fill=x.ft.notna().astype(float),dollars=np.where(x.ft.notna()&(x.payout!=.5),x.kelly*(x.cl/x.bid-1),0))
@nb.njit(parallel=True)
def sweep(start,h,v,n):
    """for every set of times, the sum of v over the sides, each at the first time of the set where it passes"""
    o=np.zeros((1<<n,v.shape[1]))
    for m in nb.prange(1<<n):
        for i in range(len(start)-1):
            for j in range(start[i],start[i+1]):
                if (m>>h[j])&1:
                    for c in range(v.shape[1]): o[m,c]+=v[j,c]
                    break
    return o
def share(x):
    """each set's filled bets and CLV in dollars, as a share of all 18's"""
    t=x.tid.to_numpy(); s=np.append(np.flatnonzero(np.r_[True,t[1:]!=t[:-1]]),len(x)).astype(np.int64)
    o=sweep(s,x.h.to_numpy(np.int64),x[['fill','dollars']].to_numpy(float),n); return o/o[ALL18]
if __name__=='__main__':
    K=np.array([bin(m).count('1') for m in range(1<<n)]); mid=np.median(D['T'].unique()); X={w:sides(d) for w,d in ROWS.items()}
    S={(w,p):share(x[q(x)]) for w,x in X.items() for p,q in (('90 days',lambda x:x['T']>0),('ending seasons left out',lambda x:~x.sport.isin(ENDING)),('last 30',lambda x:x['T']>=1795582800),('first half',lambda x:x['T']<mid),('second half',lambda x:x['T']>=mid))}
    main=[(w,p) for w in X for p in('90 days','ending seasons left out','last 30')]
    # Filled bets count most: they are what a set's choice on one half still gives on the other. CLV dollars are noisy, so capped.
    score=np.mean([S[k][:,0] for k in main],axis=0)+.35*np.mean([np.minimum(S[k][:,1],1.2) for k in main if k[1]!='last 30'],axis=0)
    for k in range(3,13):
        i=np.flatnonzero(K==k); b=i[np.argmax(score[i])]; print(k,clock(b),'|',' '.join(f"{w} {100*S[w,'90 days'][b,0]:.0f}% of the filled bets, {100*S[w,'90 days'][b,1]:.0f}% of the CLV dollars;" for w in X))
    m=bits(PICK); print('the pick ranks',1+int((score[K==7]>score[m]).sum()),'of',int((K==7).sum()),'sets of seven:',clock(m))
    for w in X:
        for a,b in (('first half','second half'),('second half','first half')):
            i=np.flatnonzero(K==7); c=i[np.argmax(S[w,a][i,0])]; f=S[w,b][i,0]; print(w,'most filled bets on the',a+':',clock(c),f"| on the {b} {100*S[w,b][c,0]:.0f}% (best there {100*f.max():.0f}%, a typical seven {100*np.median(f):.0f}%)")
    for w,d in ROWS.items():
        full=run(d,P); y=full[full.touch]
        for name,hs in (('all 18',HRS),('the 7 kept',PICK),('the 11 cut',[h for h in HRS if h not in PICK]),('kept and 7:50 PM',PICK+[19]),('kept without 12:50 PM',[h for h in PICK if h!=12]),('five: 2, 6, 9, 18, 22',[2,6,9,18,22])):
            b=run(d[d.hour.isin(hs)].reset_index(drop=True),P); r=rep(b); x=b[b.touch]; g=gain(x,y); v=x[~x.void]
            print(w.ljust(12),name.ljust(22),f"bets {r['bets']} filled {r['filled']} ({100*r['filled']/len(y):.0f}%) {r['W']}-{r['L']} profit {r['pnl']} roi {r['roi']} ±{r['roi95']} clv {r['clv']} ±{r['clv95']} against all 18 {g[0]:+.2f} ±{g[1]:.2f} harsh {rep(b,'thru')['clv']} CLV dollars {(v.stake*v.clv/100).sum():.0f} drawdown {r['dd']}")
