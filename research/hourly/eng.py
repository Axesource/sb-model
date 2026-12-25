"""The bet rules over the scan rows (sbmodel/rules.py + strict.py), and the paper record they make."""
import numpy as np,pandas as pd,csv,gzip
def tracked():
    a=set()
    for p,o in (('/home/user/w/exp/sb-model-export/data/wallet_scores.csv',open),('/mnt/project-files/wallets/tracked-wallets.csv',open),('/mnt/project-files/research/archive/2026-12-13T212206Z-cleanup-sources.csv.gz',gzip.open)):
        with o(p,'rt') as f: a|={r['wallet'].lower() for r in csv.DictReader(f)}
    return a
LIVE=dict(kelly=.25,min_bets=20,prior=50,min_edge=0.,max_drop=5.,habit=10.,strict=1,z=1.96,per_day=20.,both=5.,min_hours=0.,net=1,cap=500.,min_stake=50.,bank=10000.,wz=1.96)
def load(path,ids=None):
    d=pd.read_parquet(path)
    if ids is not None: d=d[d.w.isin(ids)]
    d=d[d.payout.notna()].reset_index(drop=True)
    for k in d.columns:
        if str(d[k].dtype) in ('Int64','Float64','Int32','Float32','boolean') : d[k]=d[k].astype('float64')
    d['role_ok']=d.role_ok.astype(bool)
    d['entry']=(d.bu/d.bs).round(3); d['stk']=d.bu.round(); d['usual']=d.med.round()
    d['hrs']=(d.gs-d.td)/3600; d['lz']=d.lc/(d.sdl/np.sqrt(d.nl)); d['perday']=d.na/90
    d['game']=d.ev.astype(str)+'|'+d.gs.astype(str)
    return d
def prep(d,p):
    """what depends on every tail at the scan: net tails, and both sides held"""
    d=d[d.role_ok if p.get('role') is None else p['role'](d)].copy()
    g=d.groupby(['T','w','cid']).tid.transform('nunique'); d['bothhere']=g>1
    k=d[d.both_*100<=p['habit']]
    a=k.groupby(['T','cid','tid']).agg(full=('stk',lambda s:0),anyw=('w','size')).reset_index() if False else None
    k=k.assign(fu=(k.stk>=k.usual).astype(int))
    s=k.groupby(['T','cid','tid']).agg(full=('fu','sum'),anyw=('fu','size')).reset_index()
    tot=s.groupby(['T','cid']).anyw.transform('sum'); s['opp']=tot-s.anyw     # a wallet on both sides counts once a side
    d=d.merge(s[['T','tid','full','anyw']],on=['T','tid'],how='left')
    o=s.groupby(['T','cid']).anyw.sum().rename('tot').reset_index(); d=d.merge(o,on=['T','cid'],how='left')
    d['netn']=d.full.fillna(0)-(d.tot.fillna(0)-d.anyw.fillna(0))
    return d
ORDER=['record','clv','both_sides','sells','both_here','size','nobid','edge','price','minimum','copyable','busy','both_often','late','outvoted']
def checks(d,p):
    clv=d.cp*d.rn/(d.rn+p['prior']); fair=d.entry*(1+clv); edge=fair/d.bid-1; drop=d.bid/d.entry-1
    if 'fair' in p: fair=p['fair'](d,fair); edge=fair/d.bid-1
    kelly=np.floor(np.where((fair>d.bid),p['bank']*p['kelly']*(fair-d.bid)/(1-d.bid),0)+1e-9)
    kelly=np.nan_to_num(kelly)
    f={'record':~(d.rn>=p['min_bets']),'clv':~(d.cp>0),'both_sides':d.both_*100>p['habit'],'sells':d.wsold*100>p['habit'],'both_here':d.bothhere,'size':d.stk<d.usual,
       'nobid':~(d.bid>0),'edge':~(edge>=p['min_edge']/100) if p['min_edge'] else ~(edge>=0),'price':(drop<-p['max_drop']/100)&~(d.nonews if 'nonews' in d else False),'minimum':kelly<p['min_stake'],
       'copyable':~(d.lz>p['z']),'busy':d.perday>p['per_day'],'both_often':d.both_*100>p['both'],'late':d.hrs<p['min_hours'],'outvoted':d.netn<p['net']}
    if not p['strict']:
        for k in ORDER[10:]: f[k]=np.zeros(len(d),bool)
    if 'extra' in p: f['extra']=~np.asarray(p['extra'](d,fair,edge),bool)
    return fair,edge,kelly,f
def run(d,p):
    fair,edge,kelly,f=checks(d,p); bad=np.zeros(len(d),bool)
    for v in f.values(): bad|=np.asarray(v,bool)
    x=d[~bad].assign(fair=fair[~bad],edge=edge[~bad],kelly=kelly[~bad])
    x=x.sort_values(['T','tid','fair','rn'],ascending=[True,True,True,False]).drop_duplicates(['T','tid'])
    x=x.sort_values(['T','edge','tid'],ascending=[True,False,True])
    bet=set(); room={}; keep=[]; st=[]
    for i,tid,g,k in zip(x.index,x.tid,x.game,x.kelly):
        if tid in bet: continue
        r=room.get(g,p['cap']); s=min(k,np.floor(r))
        if s<p['min_stake']: continue
        bet.add(tid); room[g]=r-s; keep.append(i); st.append(s)
    b=x.loc[keep].copy(); b['stake']=st
    b['touch']=b.ft.notna(); b['thru']=b.fs.notna()
    b['clv']=100*(b.cl/b.bid-1); b['clvc']=100*(b.cl-b.bid); b['roi']=100*(b.payout/b.bid-1); b['pnl']=b.stake*b.roi/100; b['void']=b.payout==.5
    return b
def cse(v,g,wt=None):
    v=np.asarray(v,float); wt=np.ones(len(v)) if wt is None else np.asarray(wt,float)
    if len(v)<2: return np.nan,np.nan
    m=(v*wt).sum()/wt.sum(); s=pd.Series((v-m)*wt).groupby(np.asarray(g)).sum(); G=len(s)
    return m,np.sqrt((s**2).sum()*G/max(G-1,1))/wt.sum()
def rep(b,how='touch'):
    x=b[b[how]]; y=x[~x.void]
    m,s=cse(y.clv,y.game); mc,sc=cse(y.clvc,y.game); r,rs=cse(x.roi,x.game,x.stake); fr,frs=cse(x.roi,x.game)
    o=x.sort_values('gs'); cum=o.groupby('gs').pnl.sum().cumsum(); dd=(cum-np.maximum(cum.cummax(),0)).min() if len(cum) else 0
    return dict(bets=len(b),filled=len(x),fill=round(100*len(x)/max(len(b),1)),W=int((y.payout>.5).sum()),L=int((y.payout<.5).sum()),staked=round(x.stake.sum()),pnl=round(x.pnl.sum()),roi=round(r,1),roi95=round(1.96*rs,1),flat=round(fr,1),flat95=round(1.96*frs,1),clv=round(m,2),clv95=round(1.96*s,2),clvc=round(mc,2),clvc95=round(1.96*sc,2),dd=round(dd))
