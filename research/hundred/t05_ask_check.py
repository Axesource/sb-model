from h import *

D = pd.read_pickle("D2.pkl")
wk = ((D.td - D.td.min()) // 604800).astype(int)
D = D[wk >= 6].copy()


@nb.njit(parallel=True)
def nxt(cid, oi, t, end, T, B, P, U, LO, HI):
    n = len(cid)
    o = np.full((n, 4), np.nan)
    for i in nb.prange(n):
        lo, hi = LO[cid[i]], HI[cid[i]]
        j = lo + np.searchsorted(T[lo:hi], t[i], side="right")
        cum = 0.0
        cs = 0.0
        while j < hi and T[j] < end[i]:
            p = P[j] if oi[i] == 0 else 1 - P[j]
            isb = B[j] if oi[i] == 0 else not B[j]
            if not isb:
                if np.isnan(o[i, 0]):
                    o[i, 0] = p
                    o[i, 1] = T[j] - t[i]
                cum += U[j]
                cs += U[j] * p
                if cum >= 200:
                    o[i, 2] = cs / cum
                    o[i, 3] = T[j] - t[i]
                    break
            j += 1
    return o


a = lambda k: D[k].to_numpy().astype(np.int64)
o = nxt(a("cid"), a("oi"), a("td"), a("gs"), T, B, P, U, LO, HI)
D["na_p"], D["na_d"], D["n2_p"], D["n2_d"] = o.T
fee = D.fee.fillna(0.05).clip(0, 0.07)
c0 = D.ask + fee * D.ask * (1 - D.ask)
D["ex"] = D["74 trees"] - 100 * (c0 - D.bid)


def sh(d, n, px):
    for p in ("tune", "check"):
        x = per(d, p)
        x = x[x[px].notna()]
        c = x[px] + x.fee.fillna(0.05).clip(0, 0.07) * x[px] * (1 - x[px])
        v = 100 * (x.close - c)
        m, se = cl_mean(v, x.ev)
        r = 100 * (x.payout / c - 1)
        rm, rs = cl_mean(r, x.ev)
        print(f"{n:32}{p:6}{len(x):6} clv {m:+.2f}±{se:.2f} med {v.median():+.2f} roi {rm:+.1f}±{rs:.1f}")


S0 = D[D.ex > 0]
D["ask_"] = D.ask
sh(D[D.ex > 0], "est ask", "ask")
sh(D[D.ex > 0], "next ask print", "na_p")
sh(D[(D.ex > 0) & (D.na_d < 600)], "next print <10min", "na_p")
sh(D[D.ex > 0], "next $200", "n2_p")
sh(D[(D.ex > 0) & (D.n2_d < 3600)], "next $200 <1h", "n2_p")
x = per(S0, "check")
print(x.groupby("sport").agg(n=("clv", "size"), clv=("clv", "mean"), roi=("roi", "mean")).sort_values("n").tail(12))
print(
    x.ev.nunique(),
    x[["bid", "ask", "close", "entry", "na_p", "payout", "agb", "aga", "vol", "sport", "ev"]]
    .sample(25, random_state=1)
    .to_string(),
)
D.to_pickle("D3.pkl")
