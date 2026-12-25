"""the last 30 days, once: every change that passed the first 60, and those together"""
import json; from var import *
S=1795582800; R=pd.read_pickle('tune.pkl'); go_=list(R[R.go].name); vs=V(json.load(open('badcells.json'))); D=full('hourly'); I=ids()
def comb(ns):
    p={}; ex=[]; po=[]
    for n in ns:
        for k,v in vs[n].items():
            if k=='extra': ex.append(v)
            elif k=='post': po.append(v)
            else: p[k]=v
    if ex: p['extra']=lambda d,f,e:np.logical_and.reduce([np.asarray(x(d,f,e),bool) for x in ex])
    if po:
        def post(b):
            for q in po: b=q(b)
            return b
        p['post']=post
    return p
sets={'tracked':D[D.w.isin(I)],'all':D}; dl={k:prep(v,LIVE) for k,v in sets.items()}; base={k:go(v,{},dl[k]) for k,v in sets.items()}
import sys; combos=json.loads(sys.argv[1]) if len(sys.argv)>1 else {}
rows=[]
for n,p in [('live',{})]+[(n,vs[n]) for n in go_]+[(k,comb(v)) for k,v in combos.items()]:
    r=dict(name=n)
    for w in sets:
        b=go(sets[w],p,dl[w]); 
        for per in ('a','b'):
            m=(lambda q:q['T']<S) if per=='a' else (lambda q:q['T']>=S)
            x,y=b[m(b)],base[w][m(base[w])]
            if w=='all' and per=='a': continue
            q=rep(x); h=rep(x,'thru'); g=gain(x[x.touch],y[y.touch]); gr=gain(x[x.touch],y[y.touch],'roi',True); gh=gain(x[x.thru],y[y.thru])
            t={'a':'tune ','b':'test '}[per]+w[:1]+' '
            r.update({t+'n':q['filled'],t+'clv':q['clv'],t+'d':round(g[0],2),t+'e':round(g[1],2),t+'roi':q['roi'],t+'droi':round(gr[0],1),t+'pnl':q['pnl'],t+'dthru':round(gh[0],2)})
    r['keep']=bool(r['test t d']>0 and r['test t droi']>0 and r['test t n']>=100 and r['test t d']>r['test t e'] and r['test a d']>0) if n!='live' else None
    rows.append(r)
T=pd.DataFrame(rows); pd.set_option('display.width',300); print(T.to_string()); T.to_pickle('test.pkl')
