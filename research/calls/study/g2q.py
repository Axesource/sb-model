import numpy as np,numba as nb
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
