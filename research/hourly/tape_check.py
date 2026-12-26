"""how much of the live database's tail bets the tape has, and whether they agree. Needs the export in $EXPORT"""
import duckdb,os,pandas as pd
TAPE=os.environ['TAPE']
t=pd.read_csv(os.environ['EXPORT']+'/tail_bets_90d.csv',dtype={'token_id':str}); c=duckdb.connect('b.db',read_only=True)
k=c.sql("select token,ev from cat").df(); print('more-markets slugs', c.sql(f"select count(*) from read_csv('{TAPE}/catalogue.csv.gz',header=true,quote='\"',escape='\"',all_varchar=true) where event_slug like '%more-markets%'").fetchall())
t['in']=t.token_id.isin(k.token); t['wk']=pd.to_datetime(t.game_start,unit='s').dt.strftime('%m-%d').str[:4]
print(len(t),t['in'].mean()); print(t.groupby('wk')['in'].agg(['mean','size']).T.to_string()); g=t[~t['in']]; print(g.groupby(['sport','market_type']).size().sort_values(ascending=False).head(14))
# do the trades agree where both exist
W=c.sql("select k.token token_id, wal.wallet, kp.bu,kp.px,kp.lag,kp.cl from kp join wal using(w) join cat k using(tid) where wal.wallet in (select distinct wallet from t)").df()
m=t[t['in']&(t.buy_usdc>=5)].merge(W,on=['token_id','wallet'],how='left'); m['wk2']=(m.game_start>1796360400)
for f,x in m.groupby('wk2'): print('after Dec 4' if f else 'before',len(x),'found',x.bu.notna().mean(),'stake within 5%',((x.bu/x.buy_usdc-1).abs()<.05).mean(),'close within 2c',((x.cl-x.close_price).abs()<.02).mean(),'lag within 2c',((x.lag-x.lag_price).abs()<.02).mean())
