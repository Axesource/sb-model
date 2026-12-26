"""The 73 changes to the live rules, and how a changed record is compared with the live one"""
from eng import *
from qsim import F
SOC=None
def nt(x): return np.asarray(x,bool)
ESP={'cs2','lol','dota2','val','valorant','sc2','r6siege','ow','codmw','mlbb','hok','wildrift','rl','easfc'}
US={'nba','nfl','mlb','nhl','wnba','cfb','cbb','ncaab','cwbb','ufc','mma','atp','wta','itf','ipl','boxing','golf','pga','f1','kbo','npb','khl'}
def refill(b,bid,end=None,td=None):
    b=b.copy(); b['bid']=np.round(bid,4); b=b[(b.bid>0.005)]
    e=b.gs if end is None else end.loc[b.index]
    q=F(b.cid,b.oi,b.td,b.bid,e); b['ft']=q[:,0]; b['fs']=q[:,1]; return grade(b)
def grade(b):
    b=b.copy(); b['touch']=b.ft.notna(); b['thru']=b.fs.notna(); b['clv']=100*(b.cl/b.bid-1); b['clvc']=100*(b.cl-b.bid); b['roi']=100*(b.payout/b.bid-1); b['pnl']=b.stake*b.roi/100; return b
def V(bad_cells=()):
    X=lambda fn:{'extra':fn}
    v={'bets50':dict(min_bets=50),'bets100':dict(min_bets=100),'prior100':dict(prior=100),'prior200':dict(prior=200),
    'copyz1':dict(z=1.),'copyz2.5':dict(z=2.5),'copyz3':dict(z=3.),'tailz2.5':dict(role=lambda d:d.role_ok&(d.wz>2.5)),'tailz3':dict(role=lambda d:d.role_ok&(d.wz>3)),
    'both2.5':dict(both=2.5),'sells5':X(lambda d,f,e:d.wsold<=.05),'sells20':dict(sells=20),'day10':dict(per_day=10.),'day50':dict(per_day=50.),
    'off:copyable':dict(z=-99.),'off:busy':dict(per_day=1e9),'off:both_often':dict(both=10.),'off:outvoted':dict(net=-99),'off:strict':dict(strict=0),
    'off:size':dict(size=0),'size2x':X(lambda d,f,e:d.stk>=2*d.usual),'net2':dict(net=2),
    'hrs>2':dict(min_hours=2.),'hrs>6':dict(min_hours=6.),'hrs>12':dict(min_hours=12.),'hrs<6':X(lambda d,f,e:d.hrs<6),'hrs<12':X(lambda d,f,e:d.hrs<12),
    'no spreads':X(lambda d,f,e:d.mt!='spreads'),'no totals':X(lambda d,f,e:d.mt!='totals'),'moneyline':X(lambda d,f,e:d.mt=='moneyline'),
    'no soccer':X(lambda d,f,e:d.sport.isin(ESP|US)),'esports':X(lambda d,f,e:d.sport.isin(ESP)),
    'cut cells':X(lambda d,f,e:~(d.sport+'|'+d.mt).isin(bad_cells)),
    'px20-80':X(lambda d,f,e:d.bid.between(.2,.8)),'px<70':X(lambda d,f,e:d.bid<=.7),'favs':X(lambda d,f,e:d.bid>=.5),'dogs':X(lambda d,f,e:d.bid<.5),
    'edge1':dict(min_edge=1.),'edge2':dict(min_edge=2.),'edge3':dict(min_edge=3.),'edge5':dict(min_edge=5.),'edge<10':X(lambda d,f,e:e<=.10),
    'drop0':dict(max_drop=0.),'drop1':dict(max_drop=1.),'drop3':dict(max_drop=3.),'drop10':dict(max_drop=10.),'only fallen':X(lambda d,f,e:d.bid<d.entry-.0005),
    'spread2':X(lambda d,f,e:(d.ask-d.bid)<=.0205),'fresh1h':X(lambda d,f,e:np.minimum(d.agb,d.aga)<=3600),'mom>=0':X(lambda d,f,e:d.mom>=0),'imb>0':X(lambda d,f,e:d.imb>0),
    'fair lagged':dict(fair=lambda d,f:d.entry+d.lc/100*d.nl/(d.nl+50)),'fair half mid':dict(fair=lambda d,f:(f+(d.bid+d.ask)/2)/2),
    'conf50':X(lambda d,f,e:d.conf>=50),'conf55':X(lambda d,f,e:d.conf>=55),'conf60':X(lambda d,f,e:d.conf>=60),
    'flat100':dict(post=lambda b:grade(b.assign(stake=100))),'kelly1/8':dict(kelly=.125),'kelly1/2':dict(kelly=.5),'min$25':dict(min_stake=25.),'cap300':dict(cap=300.),'cap1000':dict(cap=1000.),
    'bid-1c':dict(post=lambda b:refill(b,b.bid-.01)),'bid-2c':dict(post=lambda b:refill(b,b.bid-.02)),'bid+1c':dict(post=lambda b:refill(b[b.bid+.01<b.fair],(b.bid+.01)[b.bid+.01<b.fair])),
    'cancel3h':dict(post=lambda b:refill(b,b.bid,np.minimum(b.gs,b.td+3*3600))),'cancel6h':dict(post=lambda b:refill(b,b.bid,np.minimum(b.gs,b.td+6*3600))),
    'expire30m':dict(post=lambda b:refill(b,b.bid,b.gs-1800)),'expire60m':dict(post=lambda b:refill(b,b.bid,b.gs-3600)),
    'bettor3/day':dict(post=lambda b:b[b.assign(D=(b['T']-18000)//86400).groupby(['w','D']).cumcount()<3]),
    'to noon':X(lambda d,f,e:d.hour<12),'from noon':X(lambda d,f,e:d.hour>=12),'to 5pm':X(lambda d,f,e:d.hour<17)}
    return v
from news import News
NW=News()
_SC={}
def scans(d): 
    if 'x' not in _SC: raise SystemExit('set scans')
    return _SC['x']
def full(name):
    D=load(f'd_{name}.parquet'); x=pd.read_parquet(f'c_{name}.parquet'); D['conf']=x.conf.to_numpy(); D['nonews']=x.nonews.to_numpy(); _SC['x']=np.unique(D['T']); return D
def ids():
    import duckdb; W=duckdb.connect('b.db',read_only=True).sql('select * from wal').df(); return set(W[W.wallet.isin(tracked())].w)
def go(d0,p,dl=None):
    q={**LIVE,**p}; 
    d=dl if (dl is not None and 'role' not in p) else prep(d0,q)
    if 'sells' in p: d=d.assign(wsold=d.wsold*10/p['sells'])
    if 'size' in p: d=d.assign(usual=0)
    b=run(d,q); b=p['post'](b) if 'post' in p else b
    return grade(NW.cancel(b,scans(d0)))
def gain(x,b,col='clv',w=False):
    """difference of means with an error clustered by game (the shared bets cancel)"""
    x=x[~x.void];b=b[~b.void]
    wx=x.stake if w else pd.Series(1.,x.index); wb=b.stake if w else pd.Series(1.,b.index)
    mx,mb=(x[col]*wx).sum()/wx.sum(),(b[col]*wb).sum()/wb.sum()
    s=pd.concat([((x[col]-mx)*wx/wx.sum()).groupby(x.game).sum(),-((b[col]-mb)*wb/wb.sum()).groupby(b.game).sum()]).groupby(level=0).sum()
    return mx-mb,1.96*np.sqrt((s**2).sum())
