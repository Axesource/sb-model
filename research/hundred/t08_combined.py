import os
from h import *

X = pd.read_pickle("X.pkl")
zl = s.rlc / (s.sdl / np.sqrt(s.rn))
act = s.na / 90
h = (s.gs - s.td) / 3600
C = {
    "cell z>1.96": zl > 1.96,
    "<=20/day": act <= 20,
    "both<=5%": s.wboth <= 0.05,
    "edge>=2%": s.edge >= 0.02,
    "6h+": h >= 6,
    "moneyline": s.mt.isin(["moneyline"]),
    "paid ask": s.tkshare >= 0.5,
    "net>=1": X.nf > X.nag,
}
trk = pd.read_csv(os.environ["TRACKED_CSV"])
c2 = duckdb.connect()
c2.register("t", pd.DataFrame({"a": trk.wallet.str.lower()}))
tr = set(c2.sql("select (hash(a)>>1)::bigint from t").df().iloc[:, 0])
T_ = s.w.isin(tr)


def frame(ks, extra=None, cxl=0):
    m = np.ones(len(s), bool)
    for k in ks:
        m &= NB(C[k])
    if extra is not None:
        m &= NB(extra)
    d = dd(s[pick(x=m)]).copy()
    if cxl:
        x = F(d.cid, d.oi, d.td, d.bid, d.gs - 60 * cxl)
        d["touch"] = ~np.isnan(x[:, 0])
        d["thru"] = ~np.isnan(x[:, 1])
    return d


def show(n, d):
    r = ev1(d)
    o = f"{n:58}"
    for p in ("tune", "check"):
        q = r[p]
        y = per(d, p)
        w = (y.gs.max() - y.gs.min()) / 604800
        cp = 100 * y[y.touch].clvp.mean()
        cs = 100 * y[y.thru].clvp.mean()
        cl = 100 * y[y.touch].edge.mean()
        o += f"|| {q['n'] / w:5.0f}/wk strict {q['thru']['clv']:+.2f}±{q['thru']['se']:.2f} touch {q['touch']['clv']:+.2f}±{q['touch']['se']:.2f} roi {q['touch']['roi']:+.1f}±{q['touch']['rse']:.1f} clv% {cs:+.1f}/{cp:+.1f} claim {cl:.1f} "
    print(o)


show("current", BASE)
ks = []
cur = ev1(BASE)["tune"]["thru"]["clv"]
while True:  # greedy on tuning only, keeping at least 15% of the bets
    best = None
    for k in C:
        if k in ks:
            continue
        d = per(frame(ks + [k]), "tune")
        if len(d) < 0.15 * len(per(BASE, "tune")):
            continue
        y = d[d.thru]
        m, se = cl_mean(y.clv, y.ev)
        if best is None or m > best[0]:
            best = (m, k)
    if best is None or best[0] <= cur + 0.02:
        break
    cur = best[0]
    ks.append(best[1])
    show(" + ".join(ks), frame(ks))
# The rule as built (sbmodel/strict.py): the five tests the first run of this search chose, fixed since then.
ks = ["cell z>1.96", "6h+", "net>=1", "<=20/day", "both<=5%"]
show("strict rule", frame(ks))
show("strict rule, cancel 60 min before", frame(ks, cxl=60))
show("strict rule, tracked wallets", frame(ks, T_))
show("current, tracked", frame([], T_))
for k in C:
    if k in ks:
        show("strict rule without " + k, frame([j for j in ks if j != k]))
show("all but moneyline", frame([k for k in ("cell z>1.96", "<=20/day", "both<=5%", "edge>=2%")]))
f = frame(ks)
g = f[f.touch]
print(f.groupby("sport").agg(n=("clv", "size")).sort_values("n").tail(12).T.to_string())
mth = pd.to_datetime(f.gs, unit="s").dt.strftime("%m")
print(
    f.assign(m=mth)
    .groupby("m")
    .apply(
        lambda x: pd.Series(
            {
                "n": len(x),
                "strict": x[x.thru].clv.mean(),
                "touch": x[x.touch].clv.mean(),
                "roi": 100 * x[x.touch].roi.mean(),
            }
        )
    )
    .round(2)
)
print("wallets", f.w.nunique(), "top5 share", f.w.value_counts().head(5).sum() / len(f))
