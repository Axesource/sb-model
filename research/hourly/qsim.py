"""The best bid and ask at a moment, read from the resting orders that traded, and whether a resting buy filled"""
import numpy as np, numba as nb, pandas as pd, duckdb

_z = np.load("ev.npz", allow_pickle=True)
C = _z["cid"].astype(np.int64)
T = _z["ts"].astype(np.int64)
B = _z["isbid"].astype(np.bool_)
P = _z["p0"].astype(np.float64)
U = _z["usdc"].astype(np.float64)
N = int(C.max()) + 2
LO = np.searchsorted(C, np.arange(N))
HI = np.searchsorted(C, np.arange(N), side="right")


@nb.njit(parallel=True, cache=True)
def quote(cid, oi, t, T, B, P, U, LO, HI):
    n = len(cid)
    o = np.full((n, 8), np.nan)  # bid ask agebid ageask vol mom1h imb1h lastbuy
    for i in nb.prange(n):
        lo, hi = LO[cid[i]], HI[cid[i]]
        if hi <= lo:
            continue
        j = lo + np.searchsorted(T[lo:hi], t[i], side="right") - 1
        if j < lo:
            continue
        lb = la = np.nan
        tb = ta = -1
        k = j
        while k >= lo and (tb < 0 or ta < 0) and j - k < 400:
            p = P[k] if oi[i] == 0 else 1 - P[k]
            isb = B[k] if oi[i] == 0 else not B[k]
            if isb and tb < 0:
                lb = p
                tb = T[k]
            if (not isb) and ta < 0:
                la = p
                ta = T[k]
            k -= 1
        isb = B[j] if oi[i] == 0 else not B[j]
        if isb:
            bid = lb
            ask = (
                lb + min(max((la - lb) if ta >= 0 else 0.02, 0.01), 0.02)
                if not (ta >= 0 and t[i] - ta < 600 and la > lb)
                else la
            )
        else:
            ask = la
            bid = (
                la - min(max((la - lb) if tb >= 0 else 0.02, 0.01), 0.02)
                if not (tb >= 0 and t[i] - tb < 600 and lb < la)
                else lb
            )
        o[i, 0] = bid
        o[i, 1] = ask
        o[i, 2] = t[i] - tb if tb >= 0 else 1e9
        o[i, 3] = t[i] - ta if ta >= 0 else 1e9
        v = 0.0
        im = 0.0
        p1 = np.nan
        for m in range(j, lo - 1, -1):
            v += U[m]
            if t[i] - T[m] <= 3600:
                b = B[m] if oi[i] == 0 else not B[m]
                im += -U[m] if b else U[m]  # a print at the bid is someone selling
            elif np.isnan(p1):
                p1 = P[m] if oi[i] == 0 else 1 - P[m]
            if j - m > 5000:
                break
        o[i, 4] = v
        o[i, 5] = (bid + ask) / 2 - p1 if not np.isnan(p1) else 0.0
        o[i, 6] = im
        o[i, 7] = 0.0 if isb else 1.0
    return o


@nb.njit(parallel=True, cache=True)
def fill(cid, oi, t, b, end, T, B, P, LO, HI):
    n = len(cid)
    o = np.full((n, 2), np.nan)  # time touched, time through
    for i in nb.prange(n):
        lo, hi = LO[cid[i]], HI[cid[i]]
        j = lo + np.searchsorted(T[lo:hi], t[i], side="right")
        while j < hi and T[j] < end[i]:
            p = P[j] if oi[i] == 0 else 1 - P[j]
            isb = B[j] if oi[i] == 0 else not B[j]
            if np.isnan(o[i, 0]) and ((isb and p <= b[i] + 1e-4) or p < b[i] - 1e-4):
                o[i, 0] = T[j]
            if p < b[i] - 1e-4:
                o[i, 1] = T[j]
                break
            j += 1
    return o


def Q(cid, oi, t):
    return quote(np.asarray(cid, np.int64), np.asarray(oi, np.int64), np.asarray(t, np.int64), T, B, P, U, LO, HI)


def F(cid, oi, t, b, end):
    return fill(
        np.asarray(cid, np.int64),
        np.asarray(oi, np.int64),
        np.asarray(t, np.int64),
        np.asarray(b, float),
        np.asarray(end, np.int64),
        T,
        B,
        P,
        LO,
        HI,
    )


def rt(p):
    p = np.asarray(p, float)
    tk = np.where((p < 0.04) | (p > 0.96), 0.001, 0.01)
    return np.round(np.floor(p / tk + 1e-3) * tk, 4)


def cl_mean(x, g):
    """mean and game-clustered se"""
    x = np.asarray(x, float)
    n = len(x)
    if n < 3:
        return np.nan, np.nan
    m = x.mean()
    s = pd.Series(x - m).groupby(np.asarray(g)).sum()
    return m, np.sqrt((s**2).sum()) / n



