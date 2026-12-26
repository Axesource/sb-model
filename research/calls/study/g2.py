"""Features at every 10-minute snapshot -> run/S.npz-like folder of float32 columns (run/S/*.npy)"""
import os,sys,time,numpy as np,pandas as pd,numba as nb
os.chdir('/home/user/work/run'); sys.path.insert(0,'/home/user/sb-model/research/hourly')
from qsim import T,B,P,LO,HI
from scipy.stats import norm
from scipy.special import ndtr,ndtri
t0=time.time(); say=lambda *a:print(*a,round(time.time()-t0,1),flush=True); os.makedirs('S',exist_ok=True)
m=pd.read_parquet('smk.parquet'); z=np.load('snap.npz'); I=z['i'].astype(np.int64); TT=z['t']; n=len(I); cid=m.cid.to_numpy(np.int64); c=cid[I]
save=lambda k,v:np.save(f'S/{k}.npy',np.asarray(v,np.float32))
@nb.njit(parallel=True)
def quote(c,t,T,B,P,LO,HI):
    n=len(c); o=np.full((n,5),np.nan)
    for i in nb.prange(n):
        lo,hi=LO[c[i]],HI[c[i]]; j=lo+np.searchsorted(T[lo:hi],t[i],side='right')-1
        if j<lo: continue
        lb=la=np.nan; tb=ta=-1; k=j
        while k>=lo and (tb<0 or ta<0) and j-k<400:
            if B[k]:
                if tb<0: lb=P[k]; tb=T[k]
            elif ta<0: la=P[k]; ta=T[k]
            k-=1
        if B[j]:
            bid=lb; ask=la if (ta>=0 and t[i]-ta<600 and la>lb) else lb+min(max((la-lb) if ta>=0 else .02,.01),.02)
        else:
            ask=la; bid=lb if (tb>=0 and t[i]-tb<600 and lb<la) else la-min(max((la-lb) if tb>=0 else .02,.01),.02)
        o[i,0]=bid; o[i,1]=ask; o[i,2]=t[i]-tb if tb>=0 else 1e6; o[i,3]=t[i]-ta if ta>=0 else 1e6; o[i,4]=0. if B[j] else 1.
    return o
q=quote(c,TT,T,B,P,LO,HI); bid,ask=q[:,0],q[:,1]; mid=(bid+ask)/2; say('quotes',n)
save('bid',bid); save('ask',ask); save('agb',q[:,2]); save('aga',q[:,3]); save('lastbuy',q[:,4]); np.save('S/i.npy',I.astype(np.int32)); np.save('S/t.npy',TT)
for h,k in ((600,'10m'),(3600,'1h'),(10800,'3h'),(28800,'8h'),(86400,'24h')):
    p=quote(c,TT-h,T,B,P,LO,HI); pm=(p[:,0]+p[:,1])/2; save('mom_'+k,np.where(np.isnan(pm),0,100*(mid-pm)))
say('momentum')
# ---- siblings: price implied by the other markets of the game
e=m.e.to_numpy()[I]; sp=m.sport.astype(str).to_numpy(); mt=m.mt.to_numpy(); line=m.line.to_numpy(float); a=m[m.mt=='moneyline'].drop_duplicates('e').set_index('e').o0; A=m.e.map(a); o0,o1=m.o0,m.o1
SIG={'nba':(13.5,18.0),'nfl':(11.3,13.4),'cfb':(13.9,14.8),'cbb':(11.0,17.0),'mlb':(3.9,4.12),'nhl':(2.75,2.58),'wnba':(11.0,15.6)}; ESP=['cs2','lol','dota2','val','hok','mlbb','ow','sc2']
isA=(o0==A).to_numpy(); isB=(o1==A).to_numpy(); yes=(o0=='Yes').to_numpy(); ns=np.isin(sp,list(SIG)); es=np.isin(sp,ESP)
rk=m[yes].sort_values(['e','tid0']); cnt=rk.groupby('e').cid.transform('size'); rk=rk[cnt==3]; pos=rk.groupby('e').cumcount(); order=np.full(len(m),-1); order[rk.index]=pos
kind=np.full(len(m),0)   # 1 side of a margin sport, 2 total of one, 3 esports, 4 three-way
kind[ns&np.isin(mt,['moneyline','spreads'])&(isA|isB)]=1; kind[ns&(mt=='totals')]=2; kind[es&(isA|isB|(mt=='totals'))]=3; kind[order>=0]=4
dirn=np.zeros(len(m)); dirn[(kind==1)&isA]=1; dirn[(kind==1)&isB&~isA]=-1; dirn[(kind==3)&(mt!='totals')&isA]=1; dirn[(kind==3)&(mt!='totals')&isB&~isA]=-1; dirn[(kind==4)&(order==0)]=1; dirn[(kind==4)&(order==2)]=-1; m['kind']=kind; m['dirn']=dirn; m['order']=order; m.to_parquet('smk2.parquet')
age=np.minimum(np.maximum(q[:,2],q[:,3]),172800)/3600; spr=ask-bid; v=(spr/2)**2*.5+.004**2+.006**2*np.minimum(age,24); good=(mid>.03)&(mid<.97)&(spr<.15)&(spr>0); kk=kind[I]
g=(e.astype(np.int64)*2_000_000_000+TT)//1  # event-time key
imp=np.full(n,np.nan); isd=np.full(n,np.nan); nsib=np.zeros(n)
sg1=np.array([SIG[s][0] if s in SIG else 1. for s in sp]); sg2=np.array([SIG[s][1] if s in SIG else 1. for s in sp]); mlo=np.where((sp=='mlb')&(mt=='moneyline'),-.076,0.)
Lside=np.where(mt=='moneyline',0,np.where(isA,np.abs(np.nan_to_num(line)),-np.abs(np.nan_to_num(line))))
for K in (1,2):
    j=np.flatnonzero(good&(kk==K)); i=I[j]; s=(sg1 if K==1 else sg2)[i]; d=dirn[i] if K==1 else np.ones(len(i)); L=(Lside if K==1 else line)[i]; off=mlo[i] if K==1 else 0.
    zz=ndtri(mid[j])*d-off; mu=L+s*zz; ph=norm.pdf(zz); w=ph**2/(s**2*(v[j]+.007**2)); u,iv=np.unique(g[j],return_inverse=True); W=np.bincount(iv,w); M=np.bincount(iv,w*mu); c_=np.bincount(iv); wl=W[iv]-w; ok=c_[iv]>=2
    with np.errstate(all='ignore'): ml=(M[iv]-w*mu)/wl; r=ndtr(((ml-L)/s+off)*d); sd=ph/(s*np.sqrt(wl))
    imp[j[ok]]=r[ok]; isd[j[ok]]=sd[ok]; nsib[j[ok]]=c_[iv][ok]-1
say('margin sports')
j=np.flatnonzero(good&(kk==4)); u,iv=np.unique(g[j],return_inverse=True); c_=np.bincount(iv); S_=np.bincount(iv,mid[j]); V_=np.bincount(iv,v[j]); ok=(c_[iv]==3)&(np.abs(S_[iv]-1)<.12); imp[j[ok]]=1-(S_[iv]-mid[j])[ok]; isd[j[ok]]=np.sqrt(V_[iv]-v[j])[ok]; nsib[j[ok]]=2
say('three-way')
mm=m.assign(sp=sp); tl=mm[mm.mt=='totals'].groupby('e').line.min(); hl=mm[mm.mt=='map_handicap'].groupby('e').line.min(); bo5=((mm.e.map(tl).fillna(2.5)>=3)|(mm.e.map(hl).fillna(-1.5)<=-2.5)).to_numpy(); m['bo5']=bo5; m.to_parquet('smk2.parquet')
G=np.linspace(.01,.99,246); Q=1-G; f3=[G*G*(3-2*G),.045+.98*G*G,.045+.98*Q*Q,-.018+2*G*Q,G]; f5=[G**3*(1+3*Q+6*Q*Q),.02+1.03*G**3*(1+3*Q),.02+1.03*Q**3*(1+3*G),-.01+1.22*G**3,-.01+1.22*Q**3,-.035+1-G**3-Q**3,-.017+6*G*G*Q*Q]
F=np.clip(np.array(f3+f5),.01,.99); code=np.full(len(m),-1); fl=np.zeros(len(m),bool)
for x in np.flatnonzero(kind==3):
    t_,l_,b5,a_=mt[x],line[x],bo5[x],isA[x]
    if t_=='moneyline': code[x]=5 if b5 else 0; fl[x]=not a_
    elif t_=='child_moneyline': code[x]=4; fl[x]=not a_
    elif t_=='map_handicap':
        if not b5 and l_==-1.5: code[x]=1 if a_ else 2
        elif b5 and l_ in(-1.5,-2.5): code[x]={-1.5:6,-2.5:8}[l_]+(0 if a_ else 1)
    elif t_=='totals':
        if not b5 and l_==2.5: code[x]=3
        elif b5 and l_ in (3.5,4.5): code[x]={3.5:10,4.5:11}[l_]
MV={'moneyline':.005,'map_handicap':.04,'totals':.04,'child_moneyline':.045}; mv=np.array([MV.get(x,0.)**2 for x in mt])
j=np.flatnonzero(good&(kk==3)&(code[I]>=0)); o=np.argsort(g[j],kind='stable'); j=j[o]; st=np.r_[0,np.flatnonzero(np.diff(g[j]))+1,len(j)]; pp=np.where(fl[I[j]],1-mid[j],mid[j]); vm=v[j]+mv[I[j]]; cc=code[I[j]]
@nb.njit(parallel=True)
def loo(st,c,p,vm,F):
    n=len(c); im=np.full(n,np.nan); sd=np.full(n,np.nan); K=F.shape[1]
    for a in nb.prange(len(st)-1):
        lo,hi=st[a],st[a+1]
        if hi-lo<2: continue
        tot=np.zeros(K)
        for i in range(lo,hi): tot+=(F[c[i]]-p[i])**2/vm[i]
        for i in range(lo,hi):
            ct=tot-(F[c[i]]-p[i])**2/vm[i]; w=np.exp(-.5*(ct-ct.min())); w/=w.sum(); mn=(w*F[c[i]]).sum(); im[i]=mn; sd[i]=np.sqrt((w*(F[c[i]]-mn)**2).sum())
    return im,sd
im,sd=loo(st,cc,pp,vm,F); im=np.where(fl[I[j]],1-im,im); ok=~np.isnan(im); imp[j[ok]]=im[ok]; isd[j[ok]]=sd[ok]; nsib[j[ok]]=np.repeat(np.diff(st),np.diff(st))[ok]-1
say('esports'); save('imp',imp); save('isd',isd); save('nsib',nsib); save('osd',np.sqrt(v))
# change of the implied price over the last hour
ch=np.r_[0,np.flatnonzero(np.diff(I))+1,n]
@nb.njit(parallel=True)
def back(ch,t,x,h):
    o=np.zeros(len(t))
    for a in nb.prange(len(ch)-1):
        lo,hi=ch[a],ch[a+1]; k=lo
        for i in range(lo,hi):
            while k<i and t[k]<=t[i]-h: k+=1
            r=k-1
            if r>=lo and not np.isnan(x[r]) and not np.isnan(x[i]): o[i]=x[i]-x[r]
    return o
assert (np.diff(I)>=0).all(); save('dimp_1h',100*back(ch,TT,imp,3600)); save('dimp_6h',100*back(ch,TT,imp,21600)); say('sibling moves')
print('snapshots with a sibling price',np.isfinite(imp).mean(),'fresh two-sided',np.mean((q[:,2]<7200)&(q[:,3]<7200)&good))
