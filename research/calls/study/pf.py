"""In money: $10,000, quarter Kelly on the call, $50 at least, $500 a game counting unfilled buys, one buy a side at a time. Unfilled buys free their money when they are cancelled. usage: pf.py"""
import sys; sys.path.insert(0,'/home/user/work'); from chk import *
def port(Z,life_col,fill,th,bank=10000.,kel=.25,cap=500.,mn=50.,mx=500.,minh=0.,notennis=False,cut=None):
    z=Z[(Z.ap>=th)&(Z.b>.03)&(Z.b<.97)&((Z.gs-Z.t)>=minh*3600)]
    if notennis: z=z[~z.sport.isin(['atp','wta','itf','utr'])]
    z=z.sort_values(['t','ap'],ascending=[True,False]); f=z[fill].to_numpy(); fair=z.fair.to_numpy(); b=z.b.to_numpy(); k=bank*kel*(fair-b)/(1-b); held={}; game={}; out=[]
    for i,(c,o,ev,t,fi,ki) in enumerate(zip(z.cid.to_numpy(),z.oi.to_numpy(),z.ev.to_numpy(),z.t.to_numpy(),f,k)):
        if c in held: continue                       # one side a market, once
        s=min(np.floor(ki),mx,cap-game.get(ev,0.))
        if s<mn or np.isnan(fi): continue            # an unfilled buy is cancelled at the next look and costs nothing
        held[c]=1; game[ev]=game.get(ev,0.)+s; out.append((i,s))
    x=z.iloc[[i for i,_ in out]].assign(stake=[s for _,s in out]); x['pnl']=x.stake*(x.pay/x.b-1); x['epnl']=x.stake*(x.c/x.b-1); return x
def rep(x,days,name):
    y=x[x.pay.notna()]; r=y.pnl.sum()/y.stake.sum(); g=(y.pnl-r*y.stake).groupby(y.ev).sum(); se=np.sqrt((g**2).sum())/y.stake.sum(); e=x.epnl.sum()/x.stake.sum(); d=y.assign(d=y.gs//86400).groupby('d').pnl.sum().cumsum(); dd=(d-d.cummax()).min(); print(f"{name:44} bets a day {len(x)/days:5.1f} staked a day ${x.stake.sum()/days:6,.0f} | expected from the close ${x.epnl.sum()/days:+6.0f} a day ({100*e:+.2f}%) | results ${y.pnl.sum()/days:+6.0f} a day (return {100*r:+.1f}% ±{100*se:.1f}) worst drop ${dd:,.0f}",flush=True)
if __name__=='__main__':
    D=pd.read_parquet('F_D.parquet'); S=pd.read_parquet('F_S.parquet'); lb=pd.read_parquet('F_lb.parquet')
    for k,days in (('older',55),('newer',54)):
        print('==',k)
        for nm,f in (('touch','touch'),('thru','thru')):
            b=per(lb,k); b=b[b[f]]; b=b.assign(epnl=b.stake*(b.c/b.b-1)); b['pnl']=b.stake*(b.pay/b.b-1); rep(b,days,f'live rule, every tail, {"first" if f=="touch" else "last"} in line')
        for nm,Z in (('at the scans',S),('every 10 minutes',D)):
            for fill,fn in (('ttouch','first'),('tthru','last')):
                for th in (1,1.5): rep(port(per(Z,k),None,fill,th),days,f'call>={th}c {nm}, {fn} in line')
        for fill,fn in (('ttouch','first'),('tthru','last')): rep(port(per(D,k),None,fill,1,minh=3,notennis=True),days,f'call>=1c 10 min, 3h+ out, no tennis, {fn}')
