"""The final call and the four calls that each leave one signal out, walk-forward from Sep 7 to Dec 24. usage: fin.py <threads> <variant>..."""
import sys; sys.path.insert(0,'/home/user/work'); import g4; from g7 import *
th=int(sys.argv[1]); g4.LP['num_threads']=th; sel=sel2(True); X,I,t,gs,mid,g=tab(sel); np.save('F_sel.npy',sel); y=np.clip(100*(L('cm')[sel]-mid),-12,12); say('table',X.shape); ALL=MK+S1+S2+S3+S4C
V={'all':(ALL,.35,300),'all_lite':(ALL,.15,200),'noflow':(MK+S2+S3+S4C,.15,200),'noratings':(MK+S1+S3+S4C,.15,200),'noother':(MK+S1+S2+S4C,.15,200),'nojoint':(MK+S1+S2+S3,.15,200),'market':(MK,.15,200)}
END=1798174800
for k in sys.argv[2:]:
    c,f,r=V[k]; p,imp=wf(X,y,gs,t,I,1788739200,END,c,rounds=r,frac=f); np.save(f'F_{k}.npy',p); say('done',k,int((~np.isnan(p)).sum()))
