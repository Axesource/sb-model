"""the record of the live rules: totals, schedules, breakdowns, losing bets, blocked sides -> base.json"""
import json; from var import *
S=1795582800; I=ids(); out={}
clean=lambda r:{k:(None if v!=v else float(v)) for k,v in r.items()}
PER={'90 days':lambda b:b['T']>0,'first 60':lambda b:b['T']<S,'last 30':lambda b:b['T']>=S,'Dec 4 on':lambda b:b['T']>=1796360400}
keep={}
for sch in ('hourly','onhour','old13'):
    D=full(sch)
    for who in ('tracked','all'):
        d0=D[D.w.isin(I)] if who=='tracked' else D; dl=prep(d0,LIVE)
        for st in (1,0):
            if sch!='hourly' and st==0: continue
            b=go(d0,dict(strict=st),dl); keep[(sch,who,st)]=b
            for p,m in PER.items():
                out['|'.join((sch,who,'strict' if st else 'base',p))]={h:clean(rep(b[m(b)],h)) for h in('touch','thru')}
        if sch=='hourly' and who=='tracked': live=dl
for k,v in out.items(): print(k.ljust(36),*(f"{h}: n{v[h]['filled']:.0f}/{v[h]['bets']:.0f} {v[h]['W']:.0f}-{v[h]['L']:.0f} pnl {v[h]['pnl']:.0f} roi {v[h]['roi']}±{v[h]['roi95']} clv {v[h]['clv']}±{v[h]['clv95']} dd {v[h]['dd']:.0f} |" for h in v))
def g2(a,b,h):
    x,y=a[a[h]],b[b[h]]; return [round(float(z),2) for z in (*gain(x,y),*gain(x,y,'roi',True))]
print('strict minus base (dclv,e,droi,e)'); 
for who in('tracked','all'):
    for p,m in PER.items():
        a,b=keep[('hourly',who,1)],keep[('hourly',who,0)]; print(who,p,{h:g2(a[m(a)],b[m(b)],h) for h in('touch','thru')}); out[f'strictgain|{who}|{p}']={h:g2(a[m(a)],b[m(b)],h) for h in('touch','thru')}
for o in('onhour','old13'): 
    a,b=keep[('hourly','tracked',1)],keep[(o,'tracked',1)]; out['sched|'+o]={h:g2(a,b,h) for h in('touch','thru')}; print('hourly minus',o,out['sched|'+o])
B=keep[('hourly','tracked',1)]; B.to_parquet('bets.parquet')
B['hourlab']=B.hour.astype(int).astype(str)+':50'; B['type']=B.mt
B['confb']=pd.cut(B.conf,[0,55,65,75,101],labels=['<55','55-64','65-74','75+'],right=False).astype(str)
B['edgeb']=pd.cut(B.edge*100,[0,2,3,5,8,1e3],labels=['0-2%','2-3%','3-5%','5-8%','8%+'],right=False).astype(str)
B['hrsb']=pd.cut(B.hrs,[0,.5,1,2,4,8,16,40],labels=['<30m','30-60m','1-2h','2-4h','4-8h','8-16h','16h+'],right=False).astype(str)
B['pxb']=pd.cut(B.bid,[0,.35,.5,.65,1],labels=['<35c','35-50','50-65','65+'],right=False).astype(str)
W=__import__('duckdb').connect('b.db',read_only=True).sql('select * from wal').df().set_index('w').wallet; B['wallet']=B.w.map(W)
out['cuts']={}
for k in('hour','sport','type','wallet','confb','edgeb','hrsb','pxb'):
    r=[]
    for v,x in B.groupby(k):
        if x.touch.sum()>0: r.append(dict(k=str(v),**clean(rep(x)),thru=clean(rep(x,'thru'))['clv']))
    r.sort(key=lambda z:-z['filled'] if k in('sport','type','wallet') else 0); out['cuts'][k]=r
    print('\n'+k); [print('  ',str(z['k'])[:14].ljust(14),f"{z['filled']:.0f}/{z['bets']:.0f} {z['W']:.0f}-{z['L']:.0f} pnl {z['pnl']:.0f} roi {z['roi']}±{z['roi95']} clv {z['clv']}±{z['clv95']} thru {z['thru']}") for z in r[:16]]
x=B[B.touch]; out['n_wallets']=int(x.w.nunique()); print('worst'); w=x.nsmallest(12,'pnl')[['T','ev','outcome','line','mt','bid','stake','clv','pnl']]; print(w.to_string()); out['worst']=json.loads(w.to_json(orient='records'))
lo,wi=x[x.pnl<0],x[x.pnl>0]; print('losers n',len(lo),'clv',lo.clv.mean(),'price',lo.bid.mean(),'winners',len(wi),wi.clv.mean(),wi.bid.mean()); print('filled clv',x.clv.mean(),'unfilled clv',B[~B.touch].clv.mean()); out['lossclv']=[float(lo.clv.mean()),float(wi.clv.mean()),float(B[~B.touch].clv.mean())]
# blocked: never bet; the scan where its best tail got furthest, by the check that stopped it
f=checks(live,LIVE)[3]; st=np.full(len(live),len(ORDER))
for i in range(len(ORDER)-1,-1,-1): st[np.asarray(f[ORDER[i]],bool)]=i
L=live.assign(stage=st); L=L[(L.stage<len(ORDER))&~L.tid.isin(B.tid)&(L.bid>0)].sort_values(['stage','T'],ascending=[False,True]).drop_duplicates('tid'); L['stake']=100; L=grade(L.assign(void=L.payout==.5)); L['check']=[ORDER[i] for i in L.stage]
out['blocked']=[]
print('\nblocked')
for k in ORDER:
    z=L[L.check==k]
    if z.touch.sum()>2: r=clean(rep(z)); r['thru']=clean(rep(z,'thru'))['clv']; out['blocked'].append(dict(k=k,**r)); print(k.ljust(12),f"{r['filled']:.0f} {r['W']:.0f}-{r['L']:.0f} flat roi {r['flat']}±{r['flat95']} clv {r['clv']}±{r['clv95']} thru {r['thru']}")
print('cancelled on news',int(B.cancelled.sum()),'let through',int(B.nonews.sum()),'void',int(x.void.sum()))
# can the stake fill at our price?
import duckdb
c=duckdb.connect('b.db',read_only=True); y=x[['tid','cid','oi','td','gs','bid','stake']].reset_index(drop=True); y['i']=y.index; c.register('y',y)
v=c.sql("select i, any_value(stake) stake, sum(case when y.oi=0 then e.usdc else e.usdc*(1-e.p0)/greatest(e.p0,.001) end) v from y join ev e on e.cid=y.cid and e.ts>y.td and e.ts<y.gs and (case when y.oi=0 then p0 else 1-p0 end)<=bid+1e-4 group by i").df(); print('volume at or below our price covers the stake:',(v.v>=v.stake).sum()/len(y)); out['covers']=float((v.v>=v.stake).sum()/len(y))
json.dump(out,open('base.json','w'))
