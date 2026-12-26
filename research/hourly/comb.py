"""several changes at once"""
from var import *
def comb(vs,ns):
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
