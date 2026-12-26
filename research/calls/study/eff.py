"""Do sides bought by good bettors win more often than even the closing price says? Everything before Nov 1 first, then after."""
import os,numpy as np,pandas as pd,duckdb
os.chdir('/home/user/work/run'); c=duckdb.connect('x.db',read_only=True); c.execute("attach 'b.db' as b (read_only)"); c.execute("set threads=4; set memory_limit='8GB'")
print(c.execute("describe b.kp").df()[['column_name','column_type']].T.to_string())
d=c.execute("""select p.w,p.cid,p.tid,p.sport,p.mt,p.gs,p.payout pay,p.cl,p.bu,p.lc,sk.s,sk.z,sk.n,sk.med,(p.pnl) pnl, least(24,greatest(0,floor((p.gs-1783944000)/604800)))::int k from b.kp p join sk on sk.w=p.w and sk.k=least(24,greatest(0,floor((p.gs-1783944000)/604800)))::int where p.kind=0 and p.payout is not null and p.gs>=1783944000 and p.cl between 0.03 and 0.97""").df()
cm=pd.read_parquet('cm.parquet').set_index('cid').cm; oi=c.execute("select tid,oi,ev from b.cat").df().set_index('tid'); d['oi']=oi.oi.reindex(d.tid).to_numpy(); d['ev']=oi.ev.reindex(d.tid).to_numpy(); x=cm.reindex(d.cid).to_numpy(); d['c']=np.where(d.oi==0,x,1-x); d['e']=100*(d.pay-d.c)
def cse(v,g):
    v=np.asarray(v,float); m=v.mean(); s=pd.Series(v-m).groupby(np.asarray(g)).sum(); return m,np.sqrt((s**2).sum())/len(v)
CUT=1793491200
for nm,q in (('before Nov 1',d.gs<CUT),('from Nov 1',d.gs>=CUT)):
    x=d[q]; print(nm,'picks',len(x))
    for a,b in ((-9,-1),(-1,-.5),(-.5,0),(0,.3),(.3,.6),(.6,1),(1,2),(2,20)):
        z=x[(x.s>=a)&(x.s<b)]; r=cse(z.e,z.ev); u=z[z.bu>=z.med]; r2=cse(u.e,u.ev); print(f"   skill {a:+} to {b:+}c: picks {len(z):7} wallets {z.w.nunique():6} | wins less the close {r[0]:+.2f}±{r[1]:.2f}c | at usual size or more {r2[0]:+.2f}±{r2[1]:.2f}c")
    z=x[(x.z>2.5)]; r=cse(z.e,z.ev); print('   luck-proof (z>2.5):',len(z),'%.2f±%.2f'%r)
