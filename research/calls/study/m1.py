"""Combined model of close - mid, walk-forward, OLDER GAMES ONLY (before Nov 1)."""
import os,sys,time,numpy as np,pandas as pd,lightgbm as lgb
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler
os.chdir('/home/user/work/run'); CUT=1793491200; DAY=86400; t0=time.time()
def load(check=False):
    R=pd.read_parquet('rows.parquet'); R=R if check else R[R.gs<CUT]
    R=R[R.y.abs()<60].copy(); R['D']=(R.t-R.t%DAY).astype('int64')
    R=R.merge(pd.read_parquet('s3.parquet'),on=['cid','t'],how='left').merge(pd.read_parquet('s2.parquet'),on=['cid','D'],how='left')
    return R.sort_values('t').reset_index(drop=True)
def feats(R):
    X=pd.DataFrame(index=R.index); r1=lambda a:np.sign(a)*np.log1p(np.abs(a))
    X['g3']=(100*(R.imp-R.mid)).clip(-15,15); X['isd']=100*R.isd.clip(0,.3); X['osd']=100*R.osd; X['nsib']=R.nsib
    k=R.osd**2/(R.osd**2+R.isd**2+.01**2); X['g3s']=X.g3*k
    X['g2']=(100*(R.rimp-R.mid)).clip(-25,25); X['rn']=R.rn
    for f in ('pos','neg','tpos','tneg','hi','zhi','zlo','crowd','usd','usdt'):
        for w in ('a','6','1'): X[f'{f}_{w}']=r1(R[f'f_{f}_{w}'])
    X['F']=r1(R.f_pos_a+R.f_neg_a); X['F6']=r1(R.f_pos_6+R.f_neg_6); X['F1']=r1(R.f_pos_1+R.f_neg_1)
    X['mid']=R.mid; X['spr']=100*(R.ask-R.bid); X['agb']=np.log1p(R.agb); X['aga']=np.log1p(R.aga); X['agd']=X.agb-X.aga; X['vol']=np.log1p(R.vol); X['h']=np.log(R.h)
    for f in ('mom1','mom_q15','mom_q3','mom_q8','mom_q24'): X[f]=(100*R[f]).clip(-15,15)
    X['imb']=r1(R.imb); X['imbr']=(R.imb/(R.vol+100)).clip(-1,1); X['lastbuy']=R.lastbuy; X['line']=R.line.abs()
    ESP=['cs2','lol','dota2','val','hok','mlbb','ow','sc2']; big=['nba','nfl','mlb','nhl','wnba','cfb','cbb','ufc']
    s=R.sport.astype(str); grp=np.where(s.isin(ESP),'esp',np.where(s.isin(big),s,np.where(s.isin(['atp','wta','itf','utr']),'ten','soc'))); X['grp']=pd.Categorical(grp,categories=['esp']+big+['ten','soc']).codes; X['mt']=pd.Categorical(R.mt,categories=['moneyline','spreads','totals','map_handicap','child_moneyline']).codes
    return X,grp
LP=dict(objective='regression',learning_rate=.03,num_leaves=24,min_child_samples=400,feature_fraction=.5,bagging_fraction=.6,bagging_freq=1,lambda_l2=50,verbosity=-1,num_threads=4,seed=1)
def wf(R,X,cols,start,step=14*DAY,rounds=250,clip=12,ridge=False):
    p=np.full(len(R),np.nan); gs=R.gs.to_numpy(); t=R.t.to_numpy(); y=R.y.clip(-clip,clip).to_numpy(); w=1/np.sqrt(R.groupby('cid').t.transform('size').to_numpy())
    A=X[cols]
    if ridge: A=pd.get_dummies(A.assign(grp=X.grp,mt=X.mt),columns=['grp','mt'],dtype=float).fillna(0)
    for s in np.arange(start,t.max()+1,step):
        tr=gs<s; te=(t>=s)&(t<s+step)
        if not te.any(): continue
        if ridge: sc=StandardScaler().fit(A[tr]); m=Ridge(3000).fit(sc.transform(A[tr]),y[tr],sample_weight=w[tr]); p[te]=m.predict(sc.transform(A[te]))
        else: m=lgb.train(LP,lgb.Dataset(A[tr],y[tr],weight=w[tr],categorical_feature=[c for c in ('grp','mt') if c in cols]),rounds); p[te]=m.predict(A[te])
    return p
def cse(v,g):
    v=np.asarray(v,float); m=v.mean(); s=pd.Series(v-m).groupby(np.asarray(g)).sum(); return m,np.sqrt((s**2).sum())/len(v)
if __name__=='__main__':
    R=load(); X,grp=feats(R); print(R.shape,time.time()-t0,flush=True); start=1788739200   # Sep 7
    MK=['mid','spr','agb','aga','agd','vol','h','mom1','mom_q15','mom_q3','mom_q8','mom_q24','imb','imbr','lastbuy','line','grp','mt']; S3=['g3','isd','osd','nsib','g3s']; S2=['g2','rn']; S1=[c for c in X if c.split('_')[0] in ('pos','neg','tpos','tneg','hi','zhi','zlo','crowd','usd','usdt') or c in('F','F6','F1')]
    P={}
    for k,c,rd in (('market only',MK,False),('+flow',MK+S1,False),('+siblings',MK+S3,False),('+ratings',MK+S2,False),('all',MK+S1+S2+S3,False),('all ridge',[x for x in MK+S1+S2+S3 if x not in('grp','mt')],True)):
        P[k]=wf(R,X,c,start,ridge=rd); o=~np.isnan(P[k]); q=np.abs(P[k][o]); d=R[o]; print(f"{k:12} corr {np.corrcoef(P[k][o],d.y.clip(-12,12))[0,1]:.4f}",end=' ')
        for cut in (.5,1,1.5,2,3): 
            z=q>cut; 
            if z.sum()>50: a=cse(np.sign(P[k][o][z])*d.y[z],d.ev[z]); print(f"| >{cut}c n {z.sum()} mk {d.cid[z].nunique()} drift {a[0]:+.2f}±{a[1]:.2f}",end=' ')
        print(round(time.time()-t0),flush=True)
    R['p_all']=P['all']; R['p_ridge']=P['all ridge']; R['grpn']=grp; R[['cid','t','p_all','p_ridge']].to_parquet('p_tune.parquet')
    o=R[R.p_all.notna()]; o=o[(o.p_all.abs()>1)]; print(o.assign(s=np.sign(o.p_all)*o.y).groupby(['grpn','mt']).agg(n=('s','size'),mk=('cid','nunique'),drift=('s','mean'),pred=('p_all',lambda v:v.abs().mean()),spr=('ask',lambda v:100*(v-o.loc[v.index,'bid']).mean())).query('n>100').sort_values('n',ascending=False).round(2).to_string())
