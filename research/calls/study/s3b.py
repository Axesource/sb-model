"""S3 step 2: how prices of related markets relate at the close (constants), games before Nov 1 only"""
import os,numpy as np,pandas as pd
from scipy.stats import norm
os.chdir('/home/user/work/run'); CUT=1793491200
m=pd.read_parquet('mk.parquet'); m=m[(m.gs<CUT)|(m.sport=='cbb')]
m=m[(m.close0>.06)&(m.close0<.94)&(m.vol>600)]
ml=m[m.mt=='moneyline'].drop_duplicates('ev').set_index('ev')
out={}
for sp in ('nba','nfl','cfb','cbb','mlb','nhl','wnba'):
    for mt in ('spreads','totals'):
        x=m[(m.sport==sp)&(m.mt==mt)].copy()
        if mt=='spreads':
            a=x.ev.map(ml.o0); same=x.o0==a; ok=a.notna()&((x.o0==a)|(x.o1==a)); x=x[ok]; same=same[ok]
            z=norm.ppf(x.close0); x['z']=np.where(same,z,-z); x['L']=np.where(same,x.line.abs(),-x.line.abs())   # P(A margin > L)
        else: x['z']=norm.ppf(x.close0); x['L']=x.line
        g=x.groupby('ev'); k=g.cid.transform('size')>=2; x=x[k]
        w=norm.pdf(x.z)**2*np.minimum(x.vol,20000)
        zz=x.z-(x.z*w).groupby(x.ev).transform('sum')/w.groupby(x.ev).transform('sum'); ll=x.L-(x.L*w).groupby(x.ev).transform('sum')/w.groupby(x.ev).transform('sum')
        b=(w*zz*ll).sum()/(w*ll*ll).sum(); r=zz-b*ll
        print(sp,mt,'markets',len(x),'events',x.ev.nunique(),'sigma %.2f'%(-1/b),'resid in price (c) %.2f'%(100*np.sqrt((w*(r*norm.pdf(x.z))**2).sum()/w.sum())),end=' | ')
        s=-1/b; out[(sp,mt)]=s
        if mt=='spreads':
            y=x.assign(mu=x.L+s*x.z); e=y.groupby('ev').apply(lambda d:np.average(d.mu,weights=np.minimum(d.vol,20000)),include_groups=False); j=ml.reindex(e.index); zz=norm.ppf(j.close0)
            ok=zz==zz; A=np.polyfit(e[ok],zz[ok],1); print('ML probit = %.3f + mu/%.2f'%(A[1],1/A[0]),'resid c %.2f'%(100*np.std(norm.cdf(A[1]+A[0]*e[ok])-j.close0[ok])))
        else: print()
# esports: best of 3 / 5
def bo3(p): q=1-p; return p*p*(3-2*p),p*p,2*p*q
def bo5(p): q=1-p; return p**3*(1+3*q+6*q*q),p**3*(1+3*q),p**3,1-p**3-q**3,6*p*p*q*q
G=np.linspace(.01,.99,981)
for sp in ('cs2','lol','dota2','val'):
    x=m[m.sport==sp]; mlx=x[x.mt=='moneyline'].drop_duplicates('ev').set_index('ev')
    t=m[(m.sport==sp)&(m.mt=='totals')].groupby('ev').line.min()
    h=x[(x.mt=='map_handicap')&x.ev.isin(mlx.index)].copy(); h['A']=h.o0==h.ev.map(mlx.o0)
    h['pm']=h.ev.map(mlx.close0); h['pt']=np.where(h.A,h.pm,1-h.pm); h['bo']=np.where(h.ev.map(t).fillna(2.5)<3,3,5)
    for bo,li in ((3,-1.5),(5,-1.5),(5,-2.5)):
        y=h[(h.bo==bo)&(h.line==li)]
        if len(y)<30: continue
        f=bo3 if bo==3 else bo5; T=f(G); p=np.interp(y.pt,T[0],G); im=np.interp(p,G,T[1] if li==-1.5 else T[2])
        print(sp,'bo',bo,'handicap',li,'n',len(y),'price - implied by ML: mean %.2fc sd %.2fc'%(100*(y.close0-im).mean(),100*(y.close0-im).std()),'slope',np.round(np.polyfit(im,y.close0,1),2))
    y=x[(x.mt=='totals')&x.ev.isin(mlx.index)].copy(); y['pm']=y.ev.map(mlx.close0)
    for li in (2.5,3.5,4.5):
        yy=y[y.line==li]
        if len(yy)<30: continue
        T=bo3(G) if li==2.5 else bo5(G); p=np.interp(yy.pm,T[0],G); im=np.interp(p,G,T[2] if li==2.5 else T[3] if li==3.5 else T[4])
        print(sp,'total',li,'n',len(yy),'mean diff %.2fc sd %.2fc'%(100*(yy.close0-im).mean(),100*(yy.close0-im).std()))
    y=x[(x.mt=='child_moneyline')&x.ev.isin(mlx.index)].copy(); y['pm']=np.where(y.o0==y.ev.map(mlx.o0),y.ev.map(mlx.close0),1-y.ev.map(mlx.close0)); y['bo']=np.where(y.ev.map(t).fillna(2.5)<3,3,5)
    for bo in (3,5):
        yy=y[y.bo==bo]
        if len(yy)<30: continue
        T=(bo3 if bo==3 else bo5)(G); im=np.interp(yy.pm,T[0],G); print(sp,'child bo',bo,'n',len(yy),'diff mean %.2fc sd %.2fc'%(100*(yy.close0-im).mean(),100*(yy.close0-im).std()),'slope',np.round(np.polyfit(im,yy.close0,1),2))
