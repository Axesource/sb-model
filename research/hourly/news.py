"""Past NBA injury reports (research/nba_reports.py's files, in ./nba) through the live news rule (sbmodel/nbanews.py)"""
import os,sys,gzip,json,glob,datetime as dt,duckdb,numpy as np,pandas as pd,logging
sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),'..','..')); from sbmodel import nbanews as N
logging.disable(logging.WARNING)
class News:
    def __init__(s,path='nba/nba_reports-*.json.gz'):
        s.c={}
        for f in glob.glob(path): s.c.update(json.load(gzip.open(f,'rt')))
        s.r=N.Reports(fetch=s.fetch,budget_s=1e9); s.memo={}
        c=duckdb.connect('b.db',read_only=True)
        k=c.sql("select ev,cid,string_agg(outcome,' vs. ' order by oi) t from cat where sport='nba' and mt='moneyline' group by 1,2").df()
        s.title=dict(zip(k.ev,k.t))
    def fetch(s,m):
        k=m.isoformat(timespec='minutes')
        if m.minute%30: return None
        if k not in s.c: raise ValueError('missing')
        return s.c[k]
    def ask(s,ev,gs,since,now):
        k=(ev,gs,int(since)//1800,int(now)//1800)
        if k not in s.memo: s.memo[k]=s.r.news(s.title.get(ev),float(gs),float(since),float(now))['news']
        return s.memo[k]
    def nonews(s,d):
        """rows whose price drop is let through: nba, no news since the bettor's first buy"""
        o=np.zeros(len(d),bool); m=((d.sport=='nba')&(d.bid/d.entry-1<-.0)&d.role_ok&(d.rn>=20)&(d.cp>0)&(d.bid>0)&(d.bid/d.entry<.95)&(d.stk>=d.usual)).to_numpy()
        for i,ev,gs,t1,td in zip(np.flatnonzero(m),d.ev[m],d.gs[m],d.t1[m],d.td[m]): o[i]=s.ask(ev,gs,t1,td) is False
        return o
    def cancel(s,b,scans):
        b=b.copy(); b['cancelled']=False
        for i,ev,gs,td,ft in zip(b.index[b.sport=='nba'],b.ev[b.sport=='nba'],b.gs[b.sport=='nba'],b.td[b.sport=='nba'],b.ft[b.sport=='nba']):
            end=ft if ft==ft else gs
            for t in scans[(scans>td)&(scans<end)]:
                if s.ask(ev,gs,td,t) is True: b.loc[i,['ft','fs']]=np.nan; b.loc[i,'cancelled']=True; break
        return b
