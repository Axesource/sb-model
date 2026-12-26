from sim import *

s = pd.read_pickle("S.pkl")
tail = (s.wn >= 50) & (s.wz > 1.96) & (s.wpnl > 0)
fair = s.entry * (1 + s.cp * s.rn / (s.rn + 50))
s["fair"] = fair
s["edge"] = fair / s.bid - 1
s["drop_"] = s.bid / s.entry - 1
chk = [
    ("tail", tail),
    ("rec", s.rn >= 20),
    ("clv", s.cp > 0),
    ("both", s.wboth <= 0.1),
    ("sold", s.wsold <= 0.1),
    ("here", ~(s.t0o.fillna(4e9) <= s.td)),
    ("size", s.usual_ok),
    ("edge", s.edge > 0),
    ("drop", s.drop_ >= -0.05),
]
m = np.ones(len(s), bool)


def rep(d, n):
    for nm, x in (("tune", d[d.gs < CUT]), ("check", d[d.gs >= CUT])):
        o = f"{n:8}{nm:6} n={len(x):6}"
        for k in ("touch", "thru"):
            y = x[x[k]]
            a, b = cl_mean(y.clv, y.ev)
            r, rs = cl_mean(y.roi * 100, y.ev)
            o += f" | {k} {len(y) / max(len(x), 1):.2f} clv {a:+.2f}±{b:.2f} roi {r:+.1f}±{rs:.1f}"
        a, b = cl_mean(x.clv, x.ev)
        print(o + f" | all {a:+.2f}±{b:.2f}")


for n, k in chk:
    m &= np.asarray(k.fillna(False) if hasattr(k, "fillna") else k, dtype=bool)
    d = s[m].sort_values(["td", "w"]).drop_duplicates(["tid"])
    rep(d, n)
s.to_pickle("S2.pkl")
