"""S2 step 2: for every event and day, the ratings' price for each of its markets, from closes of games started before that day -> run/s2.parquet (cid,D,rimp,rn)"""
import os,sys,time,numpy as np,pandas as pd
from scipy.stats import norm
from concurrent.futures import ProcessPoolExecutor
sys.argv=['x']; os.chdir('/home/user/work/run'); sys.path.insert(0,'/home/user/work')
import s2a
from s2a import solve,SIG,MLO,DAY,CUT
g=pd.read_parquet('g.parquet'); sc=pd.read_parquet('sc.parquet').reset_index(drop=True); m=pd.read_parquet('mk.parquet')
T0=1785100000-DAY  # Jul 26
# preseason closes say little about the season: left out of the fit
PRE={'nfl':1788912000,'nba':1792454400}   # Sep 9, Oct 20 2026
def job(a):
    pool,yc,hl,lam=a; df=(sc if pool.startswith('s_') else g); df=df[(df.pool==pool)].copy(); sign=1. if yc=='T' else -1.
    df=df.sort_values('gs').reset_index(drop=True); tm=pd.unique(np.r_[df.o0,df.o1]); ix={q:i for i,q in enumerate(tm)}; a0=df.o0.map(ix).to_numpy(); a1=df.o1.map(ix).to_numpy(); y=df[yc].to_numpy(float); gs=df.gs.to_numpy(float); lw=np.minimum(1,.1+df.v.to_numpy()/2000); ok=np.isfinite(y); pre=PRE.get(pool,0); out=[]
    # last results against the close, both sides: a small extra signal
    res=(df.pay0.to_numpy(float)-1/(1+np.exp(-(df.y.to_numpy(float) if 'y' in df else 0)))) if not pool.startswith('s_') else np.full(len(df),np.nan)
    for D in np.arange(T0-T0%DAY,gs.max()+DAY,DAY):
        te=np.flatnonzero((gs>=D)&(gs<D+2.6*DAY)); 
        if not len(te): continue
        tr=np.flatnonzero(ok&(gs<D-4*3600)&(gs>max(D-200*DAY,pre if D>pre else 0)))
        if len(tr)<25: continue
        w=lw[tr]*.5**((D-gs[tr])/DAY/hl); mean=np.average(y[tr],weights=w) if sign>0 else 0.; u=np.unique(np.r_[a0[tr],a1[tr],a0[te],a1[te]]); r=solve(np.searchsorted(u,a0[tr]),np.searchsorted(u,a1[tr]),y[tr]-mean,w,len(u),lam,sign); n=np.bincount(np.searchsorted(u,np.r_[a0[tr],a1[tr]]),weights=np.r_[w,w],minlength=len(u))
        p=mean+r[-1]+r[np.searchsorted(u,a0[te])]+sign*r[np.searchsorted(u,a1[te])]
        o=pd.DataFrame(dict(ev=df.ev.to_numpy()[te],D=int(D),pred=p,n0=n[np.searchsorted(u,a0[te])],n1=n[np.searchsorted(u,a1[te])])); out.append(o)
    o=pd.concat(out) if out else pd.DataFrame(columns=['ev','D','pred','n0','n1']); o['yc']=yc; o['pool']=pool; return o
if __name__=='__main__':
    t0=time.time(); J=[]
    for s in SIG: J+=[(s,'mu',60,.1),(s,'T',45,.3)]
    vc=g[~g.pool.isin(list(SIG))].pool.value_counts(); J+=[(p,'y',60,.1) for p in vc[vc>=60].index if not p.startswith('setka')]
    vc=sc.pool.value_counts(); J+=[(p,'y',90,.1) for p in vc[vc>=25].index]
    J.sort(key=lambda a:-(a[0]=='ten')); print(len(J),'pools')
    if os.path.exists('s2pred.parquet'): O=pd.read_parquet('s2pred.parquet')
    else:
        with ProcessPoolExecutor(4) as ex: O=pd.concat(list(ex.map(job,J,chunksize=1)))
    for q_ in ('pred','n0','n1'): O[q_]=O[q_].astype(float)
    O['D']=O.D.astype('int64'); O['rn']=np.minimum(O.n0,O.n1); O.to_parquet('s2pred.parquet'); print('preds',len(O),time.time()-t0,flush=True)
    # turn predictions into prices market by market
    mk=m[['cid','ev','sport','mt','line','o0','o1']].copy(); a=m[m.mt=='moneyline'].drop_duplicates('ev').set_index('ev').o0; mk['a']=mk.ev.map(a); out=[]
    Y=O[O.yc=='y']; M=O[O.yc=='mu']; Tt=O[O.yc=='T']
    x=mk[(mk.mt=='moneyline')&(mk.o0!='Yes')].merge(Y[['ev','D','pred','rn']],on='ev'); x['rimp']=1/(1+np.exp(-x.pred)); out.append(x[['cid','D','rimp','rn']])
    x=mk[mk.sport.isin(SIG)&mk.mt.isin(['moneyline','spreads'])&((mk.o0==mk.a)|(mk.o1==mk.a))].merge(M[['ev','D','pred','rn']],on='ev'); d=np.where(x.o0==x.a,1.,-1.); L=np.where(x.mt=='moneyline',0,d*x.line.abs()); s=x.sport.map({k:v[0] for k,v in SIG.items()})
    x['rimp']=norm.cdf(d*((x.pred-L)/s+np.where(x.mt=='moneyline',x.sport.map(MLO).fillna(0),0))); out.append(x[['cid','D','rimp','rn']])
    x=mk[mk.sport.isin(SIG)&(mk.mt=='totals')].merge(Tt[['ev','D','pred','rn']],on='ev'); s=x.sport.map({k:v[1] for k,v in SIG.items()}); x['rimp']=norm.cdf((x.pred-x.line)/s); out.append(x[['cid','D','rimp','rn']])
    # soccer: home, draw and away prices as smooth functions of the rating difference, fitted on closes before Nov 1
    lg=lambda p:np.log(np.clip(p,.02,.98)/(1-np.clip(p,.02,.98))); f=sc[(sc.gs<CUT)&(sc.v>2000)]; B=lambda y:np.c_[np.ones(len(y)),y,y**2,y**3]
    for col,c in (('h','ch'),('d','cd'),('a','ca')):
        b=np.linalg.lstsq(B(f.y.to_numpy()),lg(f[col]).to_numpy(),rcond=None)[0]; x=sc[['ev',c]].rename(columns={c:'cid'}).merge(Y[['ev','D','pred','rn']],on='ev'); x['rimp']=1/(1+np.exp(-(B(x.pred.to_numpy(float))@b))); out.append(x[['cid','D','rimp','rn']])
    # esports: map-level markets priced from the series rating
    G=np.linspace(.01,.99,981); q=1-G; ESP=['cs2','lol','dota2','val','hok','mlbb','ow','sc2']; tl=m[m.mt=='totals'].groupby('ev').line.min(); hl_=m[m.mt=='map_handicap'].groupby('ev').line.min()
    x=mk[mk.sport.isin(ESP)&mk.mt.isin(['map_handicap','child_moneyline','totals'])&((mk.o0==mk.a)|(mk.o1==mk.a)|(mk.mt=='totals'))].merge(Y[['ev','D','pred','rn']],on='ev'); bo5=(x.ev.map(tl).fillna(2.5)>=3)|(x.ev.map(hl_).fillna(-1.5)<=-2.5)
    pa=1/(1+np.exp(-x.pred.to_numpy(float))); g3=G*G*(3-2*G); g5=G**3*(1+3*q+6*q*q); p=np.where(bo5,np.interp(pa,g5,G),np.interp(pa,g3,G)); A=(x.o0==x.a).to_numpy(); pp=np.where(A,p,1-p); qq=1-pp; L=x.line.to_numpy(float)
    r=np.full(len(x),np.nan); c=(x.mt=='child_moneyline').to_numpy(); r[c]=pp[c]; h=(x.mt=='map_handicap').to_numpy(); b5=bo5.to_numpy()
    r=np.where(h&~b5&(L==-1.5),.045+.98*pp**2,r); r=np.where(h&b5&(L==-1.5),.02+1.03*pp**3*(1+3*qq),r); r=np.where(h&b5&(L==-2.5),-.01+1.22*pp**3,r); t=(x.mt=='totals').to_numpy(); r=np.where(t&~b5&(L==2.5),-.018+2*pp*qq,r); r=np.where(t&b5&(L==3.5),-.035+1-pp**3-qq**3,r); r=np.where(t&b5&(L==4.5),-.017+6*pp**2*qq**2,r); x['rimp']=r; out.append(x[x.rimp.notna()][['cid','D','rimp','rn']])
    S2=pd.concat(out).drop_duplicates(['cid','D']); S2.to_parquet('s2.parquet'); print('s2',S2.shape,time.time()-t0,flush=True)
    R=pd.read_parquet('rows.parquet'); R['D']=(R.t-R.t%DAY).astype(int); R=R.merge(S2,on=['cid','D'],how='left'); print('rows with a ratings price',R.rimp.notna().mean())
    R['gap']=100*(R.rimp-R.mid); d=R[(R.gs<CUT)&R.y.abs().lt(40)&R.gap.notna()&(R.rn>.5)].copy()
    def cse(v,g_):
        v=np.asarray(v,float); mm=v.mean(); s=pd.Series(v-mm).groupby(np.asarray(g_)).sum(); return mm,np.sqrt((s**2).sum())/len(v)
    def slope(x,y,g_):
        x=np.asarray(x,float); y=np.asarray(y,float); x0=x-x.mean(); b=(x0*y).sum()/(x0**2).sum(); r=(y-y.mean()-b*x0)*x0; s=pd.Series(r).groupby(np.asarray(g_)).sum(); return b,np.sqrt((s**2).sum())/(x0**2).sum()
    k=d.sport.where(~d.ev.isin(sc.ev),'soccer')+' '+d.mt.astype(str)
    for kk,x in d.groupby(k):
        if len(x)<700: continue
        x=x[x.gap.abs()<25]; b,s=slope(x.gap,x.y,x.ev); far=x[x.h>6]; b2,s2=slope(far.gap,far.y,far.ev) if len(far)>300 else (np.nan,np.nan)
        print(f"{kk:22} n {len(x):6} gap sd {x.gap.std():5.2f}c slope {b:+.3f} ±{s:.3f} | over 6h out {b2:+.3f} ±{s2:.3f} | gap>5c: "+' '.join(f"{cse(np.sign(z.gap)*z.y,z.ev)[0]:+.2f}±{cse(np.sign(z.gap)*z.y,z.ev)[1]:.2f} (n {len(z)})" for z in (x[x.gap.abs()>5],x[x.gap.abs()>10]) if len(z)>20))
    print(time.time()-t0)
