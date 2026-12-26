"""Does informed money at the start say more than the closing price? One row a market: the last look before the start."""
import sys; sys.path.insert(0,'/home/user/work'); from chk import *
I=L('i')[sel].astype(np.int64); t=L('t')[sel]; gs=m.gs.to_numpy()[I]; last=np.r_[np.flatnonzero(np.diff(I)),len(I)-1]; last=last[(gs[last]-t[last])<3*3600]; ii=I[last]; pay=m.pay0.to_numpy(float)[ii]; c=L('cm')[sel][last].astype(float); g_=gs[last]; ev=m.ev.to_numpy()[ii]; ok=~np.isnan(pay)&(c>.04)&(c<.96); e=100*(pay-c)
print('markets',ok.sum())
def slope(x,q):
    x=x[q]; y=e[q]; x0=x-x.mean(); b=(x0*y).sum()/(x0**2).sum(); r=(y-y.mean()-b*x0)*x0; s=pd.Series(r).groupby(ev[q]).sum(); return b*x.std(),np.sqrt((s**2).sum())/(x0**2).sum()*x.std()
F={k:L(k)[sel][last].astype(float) for k in ('f_pos_all','f_neg_all','f_hi_all','f_zhi_all','f_zlo_all','f_crowd_all','f_usd_all','f_net_all','f_big_all','f_new_all','w4_all','w4_sum','x_pos_all','x_w4_sum','mom_24h','mom_3h','vw_all','skv_all')}; F['pos+neg']=F['f_pos_all']+F['f_neg_all']; F['call then']=P_('all')[last].astype(float); X3=100*(L('imp')[sel][last]-(L('bid')[sel]+L('ask')[sel])[last]/2); F['other markets']=np.nan_to_num(np.clip(X3,-10,10)); F['ratings']=np.nan_to_num(np.clip(100*(L('rimp')[sel][last]-c),-20,20)); F['price']=c
for k,x in F.items():
    o=ok&~np.isnan(x); a=slope(np.clip(x,*np.quantile(x[o],[.005,.995])),o&(g_<CUT)); b=slope(np.clip(x,*np.quantile(x[o],[.005,.995])),o&(g_>=CUT)); print(f"{k:14} cents a standard deviation: older {a[0]:+.2f}±{a[1]:.2f} (t {a[0]/a[1]:+.1f}) | newer {b[0]:+.2f}±{b[1]:.2f} (t {b[0]/b[1]:+.1f})")
