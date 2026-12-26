from h import *

X = pd.read_pickle("X.pkl")
pre = NB(pick(edge=None, drop=None, here=None))
A = s[pre].copy()


def redo(td, end=None, price=None, d=A, rules=True):
    d = d.copy()
    d["td"] = td
    d = d[d.td < d.gs - 120]
    q = Q(d.cid, d.oi, d.td)
    d["bid"] = rt(q[:, 0])
    d["ask"] = q[:, 1]
    d["agb"] = q[:, 2]
    d["aga"] = q[:, 3]
    d["vol"] = q[:, 4]
    d["lastbuy"] = q[:, 7]
    d = d[(d.bid > 0.01) & (d.bid < 0.985)]
    if rules:
        d = d[(d.fair > d.bid) & (d.bid / d.entry - 1 >= -0.05) & (d.t0o.fillna(4e9) > d.td)]
    d["ob"] = d.bid if price is None else price(d)
    d = d[(d.ob > 0.005) & (d.ob < 0.99)]
    return settle(d, end)


def settle(d, end=None):
    d = d.copy()
    e = d.gs if end is None else np.minimum(d.gs, end(d))
    x = F(d.cid, d.oi, d.td, d.ob, e)
    d["touch"] = ~np.isnan(x[:, 0])
    d["thru"] = ~np.isnan(x[:, 1])
    d["clv"] = 100 * (d.close - d.ob)
    d["roi"] = d.payout / d.ob - 1
    return dd(d)


def taker(d):
    d = d.copy()
    d["touch"] = d["thru"] = True
    c = d.ask + d.fee.fillna(0.05).clip(0, 0.07) * d.ask * (1 - d.ask)
    d["ob"] = c
    d["clv"] = 100 * (d.close - c)
    d["roi"] = d.payout / c - 1
    return d


idea(41, "Reaction time (min)", {m: redo(A.tsig + 60 * m) for m in (1, 5, 15, 60, 180)})
B0 = redo(A.tsig + 1800)


def fr(b, l=""):
    for p in ("tune", "check"):
        x = per(b, p)
        print("   ", l, p, "fill touch", round(x.touch.mean(), 3), "thru", round(x.thru.mean(), 3))


fr(B0)
fr(redo(A.tsig + 60), "1min")
idea(42, "Take the ask", {"ask 30m": taker(B0), "ask 1m": taker(redo(A.tsig + 60))})
idea(
    43,
    "Bid plus a tick",
    {"+1": redo(A.tsig + 1800, price=lambda d: np.minimum(d.bid + 0.01, np.round(d.ask - 0.01, 3)))},
)
idea(44, "Bid less ticks", {k: redo(A.tsig + 1800, price=lambda d: d.bid - k / 100) for k in (1, 2, 3)})
idea(
    45,
    "At bettor entry",
    {
        "entry": redo(A.tsig + 1800, price=lambda d: np.minimum(rt(d.entry), d.ask - 0.01)),
        "fair-1c": redo(A.tsig + 1800, price=lambda d: np.minimum(rt(d.fair - 0.01), d.ask - 0.01)),
    },
)
idea(46, "Cancel after hours", {h: redo(A.tsig + 1800, end=lambda d: d.td + 3600 * h) for h in (1, 3, 6, 12)})
idea(47, "Cancel before start (min)", {m: redo(A.tsig + 1800, end=lambda d: d.gs - 60 * m) for m in (15, 30, 60, 120)})
idea(48, "Drop allowed", {k: V(drop=s.drop_ >= -k / 100) for k in (0, 1, 3, 10)})
idea(49, "No drop at all", {"bid>=entry": V(drop=s.bid >= s.entry - 1e-4)})
idea(
    50, "Skip ran-up prices", {"<= entry": V(x=s.bid <= s.entry + 1e-4), "<= entry-1c": V(x=s.bid <= s.entry - 0.0099)}
)
sp = s.ask - s.bid
idea(51, "Skip wide spreads", {k: V(x=sp <= k / 100 + 1e-4) for k in (1, 2, 3)})
idea(52, "Wide spreads only", {">1c": V(x=sp > 0.0101), ">2c": V(x=sp > 0.0201)})
idea(53, "Volume needed", {k: V(x=s.vol >= k) for k in (1e3, 1e4, 5e4)})
idea(54, "Leave out busiest", {k: V(x=s.vol < k) for k in (1e4, 1e5, 1e6)})
tk = taker(B0)
idea(55, "Take ask in low-fee markets", {"free": tk[tk.fee < 0.001], "<=3%": tk[tk.fee < 0.031]})


def hybrid(m):
    d = B0.copy()
    e = np.maximum(d.gs - 60 * m, d.td)
    x = F(d.cid, d.oi, d.td, d.ob, e)
    q = Q(d.cid, d.oi, e)
    c = q[:, 1] + 0.05 * q[:, 1] * (1 - q[:, 1])
    o = d.copy()
    for k, j in (("touch", 0), ("thru", 1)):
        f = ~np.isnan(x[:, j])
        px = np.where(f, d.ob, c)
        o[k] = True
        o["clv_" + k] = 100 * (d.close - px)
        o["roi_" + k] = d.payout / px - 1
    o["clv"] = o.clv_thru
    o["roi"] = o.roi_thru
    return o


idea(56, "Rest then take", {m: hybrid(m) for m in (5, 60)})


def cancelfall(
    k,
):  # cancel when the best bid prints k below: the fill then needs to come before; approximated by "touch then fall in one step"
    d = B0.copy()
    lo = F(d.cid, d.oi, d.td, d.ob - k + 0.0001, d.gs)[:, 0]
    x = F(d.cid, d.oi, d.td, d.ob, d.gs)
    d["touch"] = ~np.isnan(x[:, 0])
    d["thru"] = ~np.isnan(x[:, 1])
    return d


idea(57, "Cancel when bid falls 2c", {"(a fall through us fills us first)": cancelfall(0.02)})
idea(58, "Fresh quote only", {k: V(x=np.minimum(s.agb, s.aga) <= k * 60) for k in (10, 60, 360)})
print("#59 touch vs strict on the base rule: see touch/strict columns")
idea(60, "Last trade a buy", {"buy": V(x=s.lastbuy == 1), "sell": V(x=s.lastbuy == 0)})
json.dump(R, open("r3.json", "w"), default=float)
