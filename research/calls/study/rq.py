"""Idea 9 and the attack on real quotes: every real bid and ask the live system logged from Dec 11, with the call at that moment."""
import sys; sys.path.insert(0,'/home/user/work'); from chk import *; import duckdb
d=pd.read_csv('/home/user/work/real/quotes.csv.gz',dtype={'token_id':str}); c=duckdb.connect('b.db',read_only=True); c.register('d',d[['token_id']].drop_duplicates()); k=c.execute("select d.token_id,cat.cid,cat.oi,cat.sport,cat.mt,cat.gs g2,cat.ev,cat.payout p2 from d join cat on cat.token=d.token_id").df(); d=d.merge(k,on='token_id'); d=d[(d.t<d.g2-60)&d.bid.notna()&d.ask.notna()&(d.ask>d.bid)&(d.t<LIM)].drop_duplicates(['token_id','t'])
p=P_('all'); I=L('i')[sel]; t=L('t')[sel]; ok=~np.isnan(p); q=pd.DataFrame(dict(cid=m.cid.to_numpy()[I[ok]].astype('int64'),ts=t[ok].astype('int64'),p=p[ok].astype(float))).sort_values('ts'); d['t']=d.t.astype('int64'); d['cid']=d.cid.astype('int64'); d=pd.merge_asof(d.sort_values('t'),q,left_on='t',right_on='ts',by='cid',tolerance=2400); print('real quotes',len(d),'with a call',d.p.notna().sum()); d=d[d.p.notna()]
cm=pd.read_parquet('cm.parquet').set_index('cid').cm.reindex(d.cid).to_numpy(); d['c']=np.where(d.oi==0,cm,1-cm); d['call']=np.where(d.oi==0,d.p,-d.p); pay=m.set_index('cid').pay0.reindex(d.cid).to_numpy(float); d['pay']=np.where(d.oi==0,pay,1-pay)
# both sides of each quote
A=d[['cid','ev','oi','t','g2','bid','ask','c','call','pay','src','sport','mt']].copy(); Z=A.copy(); Z['oi']=1-A.oi; Z['bid']=(1-A.ask).round(4); Z['ask']=(1-A.bid).round(4); Z['c']=1-A.c; Z['call']=-A.call; Z['pay']=1-A.pay; A['logged']=1; Z['logged']=0; D=pd.concat([A,Z],ignore_index=True); D['mid']=(D.bid+D.ask)/2; D['gap']=(100*(D.ask-D.bid)).round(2); D=D.sort_values('t')
def test(z,o,name,first=True):
    o=np.round(o,4); r=nxt(z.cid.to_numpy(np.int64),z.oi.to_numpy(np.int64),(z.t+5).to_numpy(np.int64),np.minimum(z.t+3605,z.g2).to_numpy(np.int64),np.asarray(o,float),T,B,P,LO,HI); z=z.assign(o=o,f=r[:,5 if first else 4]); y=z[z.f.notna()].drop_duplicates(['cid','oi']); print(f"  {name:46} quotes {len(z):5} sides {z.groupby(['cid','oi']).ngroups:5} fills {len(y):4} close less price {f2(cse(100*(y.c-y.o),y.ev))} (won {f2(cse(100*(y.pay-y.o),y.ev))})",flush=True)
print('move from the real midpoint to the close, by the call on that side'); 
for a,b in ((-9,-1),(-1,-.5),(-.5,0),(0,.5),(.5,1),(1,1.5),(1.5,9)):
    z=D[(D.call>=a)&(D.call<b)].drop_duplicates(['cid','oi']); print(f"  call {a:+} to {b:+}: sides {len(z):5} {f2(cse(100*(z.c-z['mid']),z.ev))}")
x=D[D.logged==1]; print('only the sides the live system logged (a tail had bought them)')
for a,b in ((-9,0),(0,.5),(.5,1),(1,9)):
    z=x[(x.call>=a)&(x.call<b)].drop_duplicates(['cid','oi']); print(f"  call {a:+} to {b:+}: sides {len(z):5} {f2(cse(100*(z.c-z['mid']),z.ev))}")
for th in (.5,1,1.5):
    z=D[D.call>=th]; print(f'call >= {th}c'); w=z[z.gap>=1.95]; test(w,w.bid+.01,'gap 2c or more: one cent over the bid'); w=z[(z.gap>=1.95)]; test(w,w.bid,'   same quotes, at the bid, first in line'); test(w,w.bid,'   same quotes, at the bid, last in line',False); w=z[(z.gap<1.95)]; test(w,w.bid,'gap under 2c: at the bid, first in line'); test(w,w.bid,'gap under 2c: at the bid, last in line',False)
    y=z.assign(e=100*(z.c-z.ask-fee(z.ask))); y=y.drop_duplicates(['cid','oi']); print(f"  buying at the real ask with the fee: sides {len(y)} {f2(cse(y.e,y.ev))}"); y=z[100*(z['mid']+z.call/100-z.ask-fee(z.ask))>=.5].drop_duplicates(['cid','oi']); print(f"  ... where the call beats ask+fee by 0.5c: sides {len(y)} {f2(cse(100*(y.c-y.ask-fee(y.ask)),y.ev))}")
z=D[D.call<1]; w=z[(z.gap>=1.95)]; print('call under 1c'); test(w,w.bid+.01,'gap 2c or more: one cent over the bid')
print('== the sides a tail had bought, real quotes, a buy at the real bid until the start (as the live rule does)')
def hold(z,name):
    for nm,j in (('first',5),('last',4)):
        r=nxt(z.cid.to_numpy(np.int64),z.oi.to_numpy(np.int64),(z.t+5).to_numpy(np.int64),z.g2.to_numpy(np.int64),z.bid.to_numpy(float),T,B,P,LO,HI); y=z.assign(f=r[:,j]); y=y[y.f.notna()]; print(f"  {name:22} {nm:5} in line: sides {len(z):5} fills {len(y):5} {f2(cse(100*(y.c-y.bid),y.ev))} (won {f2(cse(100*(y.pay-y.bid),y.ev))})",flush=True)
one=x.drop_duplicates(['cid','oi']); hold(one,'every logged side')
for a,b in ((-9,0),(0,.5),(.5,1),(1,9)): hold(x[(x.call>=a)&(x.call<b)].drop_duplicates(['cid','oi']),f'call {a} to {b}')
for s_ in ('fast','rule','shadow'):
    y=x[x.src==s_].drop_duplicates(['cid','oi']); hold(y,s_+' all'); hold(y[y.call>=1],s_+' call>=1'); hold(y[y.call<0],s_+' call<0')
