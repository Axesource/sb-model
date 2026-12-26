"""Fit on snapshots, walk-forward, older games only; score takers and makers at prices that really traded."""
import os,sys,time,numpy as np,pandas as pd,lightgbm as lgb
os.chdir('/home/user/work/run'); sys.path.insert(0,'/home/user/work')
CUT=1793491200; DAY=86400; t0=time.time(); say=lambda *a:print(*a,round(time.time()-t0,1),flush=True)
L=lambda k:np.load(f'S/{k}.npy',mmap_mode='r')
m=pd.read_parquet('smk2.parquet')
BASE=['agb','aga','lastbuy','mom_10m','mom_1h','mom_3h','mom_8h','mom_24h','v_1h','v_6h','v_all','vw_1h','vw_6h','vw_all']
SIB=['isd','osd','nsib','dimp_1h','dimp_6h']; FL=[f'f_{k}_{w}' for k in ('pos','neg','tpos','tneg','hi','zhi','zlo','crowd','usd','net','big','new') for w in ('10m','1h','6h','all')]+['skv_1h','skv_6h','skv_all']; XF=[f'x_{k}_{w}' for k in ('pos','tpos','neg','net','hi') for w in ('10m','1h','6h','all')]
def table(sel):
    I=L('i')[sel]; t=L('t')[sel]; X={k:np.asarray(L(k)[sel]) for k in BASE+SIB+FL+XF}
    mid=(L('bid')[sel]+L('ask')[sel])/2; X['mid']=mid; X['spr']=100*(L('ask')[sel]-L('bid')[sel]); X['g3']=np.clip(100*(L('imp')[sel]-mid),-20,20); X['g2']=np.clip(100*(L('rimp')[sel]-mid),-30,30); X['rn']=np.asarray(L('rn')[sel]); X['g3s']=X['g3']*X['osd']**2/(X['osd']**2+X['isd']**2+1e-4)
    gs=m.gs.to_numpy()[I]; X['h']=np.log((gs-t)/3600+.1); X['hod']=((t//3600)%24).astype(np.float32)
    s=m.sport.astype(str).to_numpy(); big=['nba','nfl','mlb','nhl','wnba','cfb','cbb','ufc','cs2','lol','dota2','val']; g=np.where(np.isin(s,big),s,np.where(np.isin(s,['atp','wta','itf','utr']),'ten',np.where(m.o0.eq('Yes'),'soc',np.where(np.isin(s,['hok','mlbb','ow','sc2']),'esp','oth')))); cat=big+['ten','soc','esp','oth']
    X['grp']=pd.Categorical(g,categories=cat).codes[I]; X['mt']=pd.Categorical(m.mt,categories=['moneyline','spreads','totals','map_handicap','child_moneyline']).codes[I]; X['ln']=np.nan_to_num(np.abs(m.line.to_numpy(float)))[I]; X['dirn']=m.dirn.to_numpy()[I]; X['kind']=m.kind.to_numpy()[I]; X['order']=m.order.to_numpy()[I]; X['ew']=np.log(m.groupby('e').cid.transform('size').to_numpy())[I]
    return pd.DataFrame(X).astype(np.float32),I,t,gs,mid,g[I]
LP=dict(objective='regression',learning_rate=.04,num_leaves=40,min_child_samples=1500,feature_fraction=.4,bagging_fraction=.5,bagging_freq=1,lambda_l2=100,verbosity=-1,num_threads=4,max_bin=127)
def base_sel(check=False):
    I=L('i')[:]; gs=m.gs.to_numpy()[I]; b,a=L('bid')[:],L('ask')[:]; mid=(b+a)/2; sel=(a-b>0)&(a-b<=.1)&(mid>.03)&(mid<.97)&(L('v_all')[:]>np.log1p(200))&((gs<CUT)|check); return np.flatnonzero(sel)
def wf(X,y,gs,t,I,start,end,cols,step=14*DAY,rounds=300,seed=1,frac=.35):
    p=np.full(len(y),np.nan,np.float32); w=(1/np.sqrt(np.bincount(I)))[I]; rng=np.random.default_rng(seed); u=rng.random(len(y))<frac; A=X[cols]; imp=0
    for s in np.arange(start,end,step):
        tr=np.flatnonzero((gs<s)&u); te=np.flatnonzero((t>=s)&(t<s+step))
        if not len(te): continue
        d=lgb.Dataset(A.iloc[tr],y[tr],weight=w[tr],categorical_feature=[k for k in ('grp','mt') if k in cols]); b=lgb.train({**LP,'seed':seed},d,rounds); p[te]=b.predict(A.iloc[te]); imp=imp+b.feature_importance('gain')
    return p,pd.Series(imp,cols).sort_values(ascending=False)
if __name__=='__main__':
    sel=base_sel(); X,I,t,gs,mid,g=table(sel); y=np.clip(100*(L('cm')[sel]-mid),-12,12); say('table',X.shape)
    start=1788739200; p,imp=wf(X,y,gs,t,I,start,CUT,list(X.columns)); say('fit'); np.save('S_p.npy',p); np.save('S_sel.npy',sel); print((imp/imp.sum()).head(30).round(3).to_string())
    o=~np.isnan(p); print('corr',np.corrcoef(p[o],y[o])[0,1])
