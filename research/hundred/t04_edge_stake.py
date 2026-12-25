from h import *

D = pd.read_pickle("D.pkl")
e = s.edge
idea(61, "Minimum edge %", {k: V(edge=e > k / 100) for k in (1, 2, 3, 5)})
idea(62, "Maximum edge %", {k: V(x=e <= k / 100) for k in (3, 5, 10)})
mid = (s.bid + s.ask) / 2
shr = s.cp * s.rn / (s.rn + 50)
shl = s.lp * s.rn / (s.rn + 50)
idea(
    63,
    "Fair from midpoint",
    {
        "mid x (1+lag clv)": V(edge=mid * (1 + shl) > s.bid),
        "edge>2%": V(edge=mid * (1 + shl) / s.bid - 1 > 0.02),
        "edge>3%": V(edge=mid * (1 + shl) / s.bid - 1 > 0.03),
    },
)


def bl(w):
    return (w * s.entry * (1 + shr) + (1 - w) * mid * (1 + shl)) / s.bid - 1


# weight fitted on tuning: regress close-mid on entry-mid
b = BASE[BASE.gs < CUT]
m = (b.bid + b.ask) / 2
y = b.close - m
xx = np.c_[b.entry - m, m * b.lp * b.rn / (b.rn + 50)]
co = np.linalg.lstsq(xx, y, rcond=None)[0]
print("close-mid ~ entry gap, shrunk lag clv:", co.round(3))
fairb = mid + co[0] * (s.entry - mid) + co[1] * mid * shl
idea(64, "Fitted blend", {k: V(edge=fairb / s.bid - 1 > k / 100) for k in (0, 1, 2, 3)})
# confidence: from cell history normal approx of P(clv>gap)
from scipy.stats import norm

gap = s.bid / s.entry - 1
ph = norm.sf((gap - s.cp) / s.sdp.clip(lower=0.01))
conf = 100 * (ph * s.rn + 25) / (s.rn + 50)
s["conf"] = conf
idea(65, "Confidence minimum", {k: V(x=conf >= k) for k in (50, 60, 65, 70)})


# sizing on the base rule
def book(d, stake, how, cap=500, bettor=None, day=None):
    d = d.assign(st=np.floor(stake)).sort_values(["td", "w"])
    d = d[(d.st >= 50)]
    d["key"] = d.ev
    used = {}
    ub = {}
    ud = {}
    out = []
    dy = (d.td // 86400).to_numpy()
    for i, (k, w_, st, g) in enumerate(zip(d.key, d.w, d.st, dy)):
        r = min(st, cap - used.get(k, 0))
        if bettor:
            r = min(r, bettor - ub.get((w_, g), 0))
        if day:
            r = min(r, day - ud.get(g, 0))
        r = r if r >= 50 else 0
        used[k] = used.get(k, 0) + r
        ub[(w_, g)] = ub.get((w_, g), 0) + r
        ud[g] = ud.get(g, 0) + r
        out.append(r)
    d["st"] = out
    d = d[(d.st > 0) & d[how]]
    pn = d.st * d.roi
    o = d.assign(p=pn).sort_values(["gs", "td", "w"])
    cu = o.p.cumsum()
    ddn = (cu.cummax() - cu).max()
    wk = o.groupby(o.gs // 604800).p.sum()
    return dict(
        n=len(o),
        staked=round(o.st.sum()),
        clv_w=round((o.st * o.clv).sum() / o.st.sum(), 2),
        clvp=round(100 * (o.st * (o.close / o.bid - 1)).sum() / o.st.sum(), 2),
        roi=round(100 * pn.sum() / o.st.sum(), 2),
        pnl=round(pn.sum()),
        dd=round(ddn),
        sharpe_wk=round(wk.mean() / wk.std() * np.sqrt(52), 2),
        expected=round((o.st * (o.close / o.bid - 1)).sum()),
    )


B = BASE.copy()
kel = 1e4 * (B.fair - B.bid) / (1 - B.bid)
SZ = {}
V_ = {
    "66 full Kelly (now)": dict(stake=kel),
    "66 half": dict(stake=kel / 2),
    "66 quarter": dict(stake=kel / 4),
    "67 flat $100": dict(stake=0 * kel + 100),
    "68 cap $100": dict(stake=kel, cap=100),
    "68 cap $300": dict(stake=kel, cap=300),
    "69 bettor $500/day": dict(stake=kel, bettor=500),
    "69 bettor $1000/day": dict(stake=kel, bettor=1000),
    "70 day $2000": dict(stake=kel, day=2000),
    "71 skip 80c+": dict(stake=kel.where(B.bid < 0.8, 0)),
    "72 to-lose flat": dict(stake=100 / (1 - B.bid).clip(lower=0.2)),
}
for k, v in V_.items():
    SZ[k] = {}
    for p in ("tune", "check"):
        for h_ in ("touch", "thru"):
            m = (B.gs < CUT) if p == "tune" else (B.gs >= CUT)
            vv = dict(v)
            vv["stake"] = v["stake"][m]
            SZ[k][p + " " + h_] = book(B[m], how=h_, **vv)
    print(k)
    [print("    ", a, b_) for a, b_ in SZ[k].items() if "touch" in a or k.startswith("66 full")]
# calibration at close
z = (
    duckdb.connect("base.db", read_only=True)
    .sql(
        "select closes.gs,close0,payout from closes join cat using(cid) where cat.oi=0 and payout in(0,1) and vol>=1000 and close0 between .02 and .98 and lt>closes.gs-1800"
    )
    .df()
)
z["b"] = pd.cut(z.close0, [0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1])
z["p"] = np.where(z.gs < CUT, "tune", "check")
g = z.groupby(["p", "b"], observed=True).agg(n=("payout", "size"), close=("close0", "mean"), won=("payout", "mean"))
g["gap_pts"] = 100 * (g.won - g.close)
g["se"] = 100 * np.sqrt(g.won * (1 - g.won) / g.n)
print("#81", g.round(3).to_string())
json.dump(
    dict(R=R, SZ=SZ, cal=g.reset_index().astype({"b": str}).to_dict("records"), blend=list(co)),
    open("r4.json", "w"),
    default=float,
)
