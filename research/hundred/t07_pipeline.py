from h import *

P = parts()
d0 = BASE.copy()
d0["ob"] = d0.bid


def walk(d, cond, repeg=False, hrs=36):
    """hourly scans of the open buys; cond(quote, frame)-> cancel"""
    d = d.copy()
    n = len(d)
    st = {}
    for how, col in (("touch", 0), ("thru", 1)):
        ob = d.ob.to_numpy().copy()
        live = np.ones(n, bool)
        fl = np.zeros(n, bool)
        t = d.td.to_numpy().astype(np.int64)
        gs = d.gs.to_numpy().astype(np.int64)
        for j in range(hrs):
            a = t + 3600 * j
            e = np.minimum(a + 3600, gs)
            m = live & (a < gs)
            if not m.any():
                break
            x = F(d.cid[m], d.oi[m], a[m], ob[m], e[m])[:, col]
            ix = np.where(m)[0]
            h = ~np.isnan(x)
            fl[ix[h]] = True
            live[ix[h]] = False
            m = live & (e < gs)
            if m.any():
                q = Q(d.cid[m], d.oi[m], e[m])
                ix = np.where(m)[0]
                b = rt(q[:, 0])
                c = cond(b, ob[ix], d.iloc[ix])
                if repeg:
                    ob[ix[c]] = b[c]
                else:
                    live[ix[c]] = False
        st[how] = (fl, ob)
    d["touch"] = st["touch"][0]
    d["thru"] = st["thru"][0]
    if repeg:
        d["ob"] = np.where(d.thru, st["thru"][1], st["touch"][1])
        d["clv"] = 100 * (d.close - d.ob)
        d["roi"] = d.payout / d.ob - 1
    return d


idea(
    86,
    "Re-check open buys hourly",
    {
        "cancel if bid ran up 2c": walk(d0, lambda b, o, x: b >= o + 0.0199),
        "cancel if up 1c": walk(d0, lambda b, o, x: b >= o + 0.0099),
        "move up while edge>0": walk(d0, lambda b, o, x: (b > o) & (b < x.fair.to_numpy()), True),
    },
)


def endat(e):
    x = F(d0.cid, d0.oi, d0.td, d0.ob, np.minimum(d0.gs, e))
    o = d0.copy()
    o["touch"] = ~np.isnan(x[:, 0])
    o["thru"] = ~np.isnan(x[:, 1])
    return o


idea(
    87,
    "Cancel when the bettor sells",
    {
        "at once": endat(np.where(d0.tsell.fillna(4e9) > d0.td, d0.tsell.fillna(4e9), 4e9)),
        "an hour later": endat(np.where(d0.tsell.fillna(4e9) > d0.td, d0.tsell.fillna(4e9) + 3600, 4e9)),
    },
)
print("  share sold after we bet", round((d0.tsell > d0.td).mean(), 4))
tl = s[NB(P["tail"]) & NB(P["both"]) & s.usual_ok][["cid", "oi", "tsig"]].sort_values("tsig", kind="stable")
k = (tl.cid * 2 + 1 - tl.oi).to_numpy()
o = np.argsort(k, kind="stable")
K = k[o]
TT = tl.tsig.to_numpy()[o]
dk = (d0.cid * 2 + d0.oi).to_numpy()
lo = np.searchsorted(K, dk)
hi = np.searchsorted(K, dk, side="right")
e = np.array([(lambda z: z[0] if len(z) else 4e9)(TT[a:b][TT[a:b] > t]) for a, b, t in zip(lo, hi, d0.td)])
idea(88, "Cancel when a tail takes the other side", {"at once": endat(e), "an hour later": endat(e + 3600)})
print("  share", round((e < d0.gs).mean(), 3))
idea(
    89,
    "Cancel all after 6h unless re-confirmed (non-NBA news proxy)",
    {"bid down 1c at a scan": walk(d0, lambda b, o, x: b < o - 0.0001)},
)
d0["day"] = d0.td // 86400
r = d0.sort_values(["edge", "w", "tid"], ascending=[False, True, True]).groupby(["w", "day"]).cumcount()
rt_ = d0.sort_values(["td", "w", "tid"]).groupby(["w", "day"]).cumcount()
idea(
    93,
    "Bets per bettor per day",
    {f"{m} best": d0[r.reindex(d0.index) < m] for m in (1, 3, 5)}
    | {f"{m} first": d0[rt_.reindex(d0.index) < m] for m in (1, 3, 5)},
)
json.dump(R, open("r7.json", "w"), default=float)
# claimed edge against what the bets got
b = BASE.copy()
b["q"] = pd.cut(b.edge * 100, [0, 1, 2, 3, 5, 10, 100])
g = b[b.touch].groupby("q", observed=True).agg(n=("edge", "size"), claimed=("edge", "mean"), got=("clvp", "mean"))
g["ratio"] = g.got / g.claimed
print(g.round(4))
x = b[b.touch]
print(
    "kelly fraction that claimed edge supports",
    round(np.average(x.clvp, weights=x.bid) / np.average(x.edge, weights=x.bid), 3),
    "strict",
    round(b[b.thru].clvp.mean() / b[b.thru].edge.mean(), 3),
)
