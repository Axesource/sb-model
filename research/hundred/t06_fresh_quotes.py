from h import *

X = pd.read_pickle("X.pkl")
fr = (s.agb <= 7200) & (s.aga <= 7200) & (s.vol >= 500)


def cmp(n, m):
    b = dd(s[pick(x=fr)])
    d = dd(s[pick(x=fr & m if m is not None else fr)])
    r = ev1(d, b)
    a, c = r["tune"], r["check"]
    print(
        f"{n:26}"
        + " || ".join(
            f"{p['n']:6} strict {p['thru']['clv']:+.2f} (t{p['thru']['t']:+.1f}) touch {p['touch']['clv']:+.2f} (t{p['touch']['t']:+.1f}) roi {p['touch']['roi']:+.1f}±{p['touch']['rse']:.1f} filltouch {p['touch']['f'] / max(p['n'], 1):.2f}"
            for p in (a, c)
        )
    )


zl = s.rlc / (s.sdl / np.sqrt(s.rn))
act = s.na / 90
mid = (s.bid + s.ask) / 2
m1 = s.stake / s.med
cmp("fresh-quote base", None)
C1 = {
    "cell lag z>3": zl > 3,
    "cell lag z>1.96": zl > 1.96,
    "both<=5%": s.wboth <= 0.05,
    "<=5/day": act <= 5,
    "<=20/day": act <= 20,
    "moneyline": s.mt == "moneyline",
    "no spreads": s.mt != "spreads",
    "6h+ early": (s.gs - s.td) >= 21600,
    "edge>=1": s.edge > 0.01,
    "edge>=2": s.edge > 0.02,
    "paid ask": s.tkshare >= 0.99,
    "net>=1": X.nf > X.nag,
    "2+ tails": X.nf >= 2,
    "bid<=entry-1c": s.bid <= s.entry - 0.0099,
    "conf60": None,
    "lag clv>2%": s.lp > 0.02,
    "fresh 10min": np.minimum(s.agb, s.aga) <= 600,
}
for k, m in C1.items():
    if m is not None:
        cmp(k, m)
cmp("z1.96+both5+20/d", (zl > 1.96) & (s.wboth <= 0.05) & (act <= 20))
cmp("z1.96+edge2", (zl > 1.96) & (s.edge > 0.02))
cmp("z1.96+20/d+ML", (zl > 1.96) & (act <= 20) & (s.mt == "moneyline"))
cmp("z1.96+20/d+edge1", (zl > 1.96) & (act <= 20) & (s.edge > 0.01))
cmp("z1.96+20/d+edge1+6h", (zl > 1.96) & (act <= 20) & (s.edge > 0.01) & ((s.gs - s.td) >= 21600))
cmp("z1.96+20/d+ML+6h", (zl > 1.96) & (act <= 20) & (s.mt == "moneyline") & ((s.gs - s.td) >= 21600))
cmp("z3+20/d+both5", (zl > 3) & (act <= 20) & (s.wboth <= 0.05))
