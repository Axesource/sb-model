"""S2 step 1: ratings from past closing prices. Predict each game's close from closes of games already started. Tune half-life and ridge on games before Nov 1."""
import os,time,numpy as np,pandas as pd,scipy.sparse as sp,scipy.sparse.linalg as sla
from scipy.stats import norm
from concurrent.futures import ProcessPoolExecutor
os.chdir('/home/user/work/run'); CUT=1793491200; t0=time.time(); DAY=86400
m=pd.read_parquet('mk.parquet'); SIG={'nba':(13.5,18.0),'nfl':(11.3,13.4),'cfb':(13.9,14.8),'cbb':(11.0,17.0),'mlb':(3.9,4.12),'nhl':(2.75,2.58),'wnba':(11.0,15.6)}; MLO={'mlb':-.076}
P={'atp':'ten','wta':'ten','itf':'ten','utr':'ten'}
ml=m[(m.mt=='moneyline')&(m.o0!='Yes')&m.o0.notna()&m.o1.notna()].drop_duplicates('ev').copy(); ml['pool']=ml.sport.map(P).fillna(ml.sport)
g=ml[['ev','pool','sport','gs','o0','o1','close0','vol','pay0','cid']].rename(columns={'close0':'c','vol':'v'})
# margin and total implied at the close by every market of the game
A=m[m.sport.isin(SIG)&m.close0.between(.04,.96)&(m.vol>50)].copy(); A['a']=A.ev.map(ml.set_index('ev').o0)
x=A[A.mt.isin(['spreads','moneyline'])&((A.o0==A.a)|(A.o1==A.a))].copy(); d=np.where(x.o0==x.a,1.,-1.); L=np.where(x.mt=='moneyline',0,d*x.line.abs()); s=x.sport.map({k:v[0] for k,v in SIG.items()})
z=norm.ppf(x.close0)*d-np.where(x.mt=='moneyline',x.sport.map(MLO).fillna(0),0); x['mu']=L+s*z; x['w']=norm.pdf(z)**2*np.minimum(x.vol,20000); k=x.groupby('ev'); g['mu']=g.ev.map((x.mu*x.w).groupby(x.ev).sum()/k.w.sum())
x=A[A.mt=='totals'].copy(); s=x.sport.map({k:v[1] for k,v in SIG.items()}); z=norm.ppf(x.close0); x['T']=x.line+s*z; x['w']=norm.pdf(z)**2*np.minimum(x.vol,20000); g['T']=g.ev.map((x['T']*x.w).groupby(x.ev).sum()/x.groupby('ev').w.sum())
# soccer: Yes markets in catalogue order home, draw, away (checked below)
s3=m[(m.mt=='moneyline')&(m.o0=='Yes')].sort_values(['ev','tid0']); s3=s3[s3.groupby('ev').cid.transform('size')==3]; s3['j']=s3.groupby('ev').cumcount()
w=s3.pivot(index='ev',columns='j',values='close0'); cc=s3.pivot(index='ev',columns='j',values='cid'); py=s3.pivot(index='ev',columns='j',values='pay0'); f=s3.groupby('ev').agg(sport=('sport','first'),gs=('gs','first'),v=('vol','sum'))
pr=f.index.to_series().str.extract(r'^([a-z0-9]+)-([a-z0-9]+)-([a-z0-9]+)-20\d\d')
sc=pd.DataFrame(dict(ev=f.index,pool='s_'+f.sport,sport=f.sport,gs=f.gs,o0=pr[1],o1=pr[2],h=w[0],d=w[1],a=w[2],v=f.v,ch=cc[0],cd=cc[1],ca=cc[2],pay0=py[0])).dropna()
lg=lambda p:np.log(np.clip(p,.02,.98)/(1-np.clip(p,.02,.98)))
sc['y']=(lg(sc.h)-lg(sc.a))/2; print('three-way order check: mean home %.3f draw %.3f away %.3f; draw is the 2nd in most: sd %.3f %.3f %.3f'%(sc.h.mean(),sc.d.mean(),sc.a.mean(),sc.h.std(),sc.d.std(),sc.a.std()))
g['y']=lg(g.c); g=g[g.gs.notna()&g.y.notna()]
if __name__=="__main__": g.to_parquet('g.parquet'); sc.to_parquet('sc.parquet')
def solve(tm0,tm1,y,w,n,lam,sign=-1.,lam_i=.01):
    """y = b + r[tm0] + sign*r[tm1]; ridge lam on r"""
    k=len(y); X=sp.csr_matrix((np.r_[np.ones(k),np.full(k,sign),np.ones(k)],(np.r_[np.arange(k)]*1 if False else np.r_[np.arange(k),np.arange(k),np.arange(k)],np.r_[tm0,tm1,np.full(k,n)])),shape=(k,n+1))
    W=sp.diags(w); N=(X.T@W@X)+sp.diags(np.r_[np.full(n,lam),lam_i]); return sla.spsolve(N.tocsc(),X.T@(w*y))
def walk(df,ycol,hl,lam,sign=-1.,step=2,start=None):
    df=df[df[ycol].notna()].sort_values('gs').reset_index(drop=True); tm=pd.unique(np.r_[df.o0,df.o1]); ix={a:i for i,a in enumerate(tm)}; a0=df.o0.map(ix).to_numpy(); a1=df.o1.map(ix).to_numpy(); y=df[ycol].to_numpy(float); gs=df.gs.to_numpy(float); lw=np.minimum(1,.15+df.v.to_numpy()/2000); y0=0.
    d0=(start or gs.min()+30*DAY); out=[]
    for D in np.arange(d0-(d0%DAY),gs.max()+DAY,step*DAY):
        tr=np.flatnonzero((gs<D-6*3600)&(gs>D-200*DAY)); te=np.flatnonzero((gs>=D)&(gs<D+step*DAY))
        if len(tr)<30 or not len(te): continue
        w=lw[tr]*.5**((D-gs[tr])/DAY/hl); mean=np.average(y[tr],weights=w) if sign>0 else 0.; u=np.unique(np.r_[a0[tr],a1[tr],a0[te],a1[te]]); r=solve(np.searchsorted(u,a0[tr]),np.searchsorted(u,a1[tr]),y[tr]-mean,w,len(u),lam,sign); n=np.bincount(np.searchsorted(u,np.r_[a0[tr],a1[tr]]),weights=np.r_[w,w],minlength=len(u))
        p=mean+r[-1]+r[np.searchsorted(u,a0[te])]+sign*r[np.searchsorted(u,a1[te])]; out.append(pd.DataFrame(dict(ev=df.ev.to_numpy()[te],pred=p,y=y[te],n0=n[np.searchsorted(u,a0[te])],n1=n[np.searchsorted(u,a1[te])],gs=gs[te],v=df.v.to_numpy()[te])))
    return pd.concat(out) if out else None
def job(a):
    pool,yc,hl,lam=a; df=(sc if pool.startswith('s_') else g); df=df[df.pool==pool]; df=df[df.gs<CUT] if pool!='cbb' else df
    o=walk(df,yc,hl,lam,1. if yc=='T' else -1.,3); 
    if o is None or len(o)<30: return a+(np.nan,0,np.nan)
    o=o[(o.v>1000)&(np.minimum(o.n0,o.n1)>.5)]; return a+(np.corrcoef(o.pred,o.y)[0,1] if len(o)>20 else np.nan,len(o),(o.y-o.pred).std()/o.y.std() if len(o)>20 else np.nan)
if __name__=='__main__':
    J=[(p,yc,hl,lam) for p,yc in [('nba','mu'),('nba','T'),('nfl','mu'),('nfl','T'),('cfb','mu'),('cfb','T'),('mlb','mu'),('mlb','T'),('nhl','mu'),('wnba','mu'),('wnba','T'),('cs2','y'),('lol','y'),('dota2','y'),('val','y'),('ten','y'),('ufc','y'),('s_epl','y'),('s_ucl','y'),('s_lal','y'),('s_mls','y'),('s_bra','y')] for hl in (30,90) for lam in (.1,.5)]
    with ProcessPoolExecutor(4) as ex: r=pd.DataFrame(list(ex.map(job,J,chunksize=1)),columns=['pool','y','hl','lam','corr','n','rel'])
    r.to_csv('s2_tune.csv',index=False); print(r.pivot_table(index=['pool','y','n'],columns=['hl','lam'],values='corr').round(3).to_string()); print(time.time()-t0)
