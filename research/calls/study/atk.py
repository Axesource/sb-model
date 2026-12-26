"""Try to break it: by month, by sport, fresh prices only, shuffled calls, first-hour liquidity. usage: atk.py"""
import sys; sys.path.insert(0,'/home/user/work'); from chk import *
D=pd.read_parquet('F_D.parquet'); D['h']=(D.gs-D.t)/3600; ESP=['cs2','lol','dota2','val','hok','mlbb','ow','sc2']; D['g']=np.where(D.sport.isin(ESP),'esports',np.where(D.kind==4,'soccer',np.where(D.sport.isin(['atp','wta','itf','utr']),'tennis',D.sport.astype(str))))
k=~np.isnan(P_('all')); D['agb']=np.where(D.oi==0,L('agb')[sel][k],L('aga')[sel][k]); D['aga']=np.where(D.oi==0,L('aga')[sel][k],L('agb')[sel][k]); D['mon']=pd.to_datetime(D.gs,unit='s').dt.strftime('%m'); D['wk']=(D.gs-1788739200)//604800
def row(z,n):
    f,l=fl(z,['cid','oi']); print(f"{n:34} sides {z.groupby(['cid','oi']).ngroups:5} | first {len(f):5} {f2(cse(cents(f),f.ev))} (won {f2(cse(won(f),f.ev))}) | last {len(l):5} {f2(cse(cents(l),l.ev))} (won {f2(cse(won(l),l.ev))})",flush=True)
N=per(D,'newer'); z=N[N.ap>=1]; row(z,'newer games, call>=1c')
for a,b in D[(D.ap>=1)].groupby('mon'): row(b,'month '+a)
w=[]; 
for a,b in D[D.ap>=1].groupby('wk'):
    f,l=fl(b,['cid','oi']); w.append((int(a),len(f),round(cents(f).mean(),2),len(l),round(cents(l).mean(),2)))
print('weeks (n, first, n, last):',w)
for a in ('esports','soccer','tennis','nba','nfl','cfb','cbb','nhl','ufc'): 
    if (z.g==a).sum()>300: row(z[z.g==a],a)
for a in ('moneyline','spreads','totals','map_handicap','child_moneyline'): row(z[z.mt==a],a)
row(z[(z.agb<900)&(z.aga<900)],'both prices under 15 minutes old'); row(z[(z.agb<300)&(z.aga<300)],'both prices under 5 minutes old'); row(z[(z.a-z.b)<.0105],'gap 1c'); row(z[(z.a-z.b)>.0195],'gap 2c or more')
for a,b in ((0,2),(2,6),(6,12),(12,24),(24,49)): row(z[(z.h>=a)&(z.h<b)],f'{a}-{b} hours before')
# shuffled: the call's side flipped at random game by game; and the same quotes' other side
rng=np.random.default_rng(7); e=pd.factorize(z.ev)[0]; 
t=L('t')[sel]; I=L('i')[sel].astype(np.int64); p=P_('all').copy(); evi=pd.factorize(m.ev)[0][I]; gs=m.gs.to_numpy()[I]; big=np.abs(p)>=1; R_=[]
for s in range(3):
    fl_=np.random.default_rng(s).choice([-1.,1.],evi.max()+1)[evi]; q=np.where(big&(gs>=CUT),p*fl_,np.nan); x=frame(q,sel); f,l=fl(x,['cid','oi']); R_.append((round(cents(f).mean(),2),round(cents(l).mean(),2)))
print('call side flipped at random by game: first, last',R_)
x=frame(np.where(big&(gs>=CUT),-p,np.nan),sel); row(x,'the side the call is against')
