from eng import *; import sys,time,duckdb
t=time.time(); f=sys.argv[1]
c=duckdb.connect('b.db',read_only=True); W=c.sql("select * from wal").df(); tr=tracked(); ids=set(W[W.wallet.isin(tr)].w); print('tracked on tape',len(ids),'of',len(tr))
D=load(f); 
for nm,i in (('tracked',ids),('all',None)):
    d=prep(D if i is None else D[D.w.isin(i)],LIVE)
    for s in (1,0):
        b=run(d,{**LIVE,'strict':s})
        for per,m in (('90d',b.gs>0),('first60',b['T']<1795582800),('last30',b['T']>=1795582800)):
            for h in ('touch','thru'): print(nm,'strict' if s else 'base',per,h,rep(b[m],h))
    print(time.time()-t)
