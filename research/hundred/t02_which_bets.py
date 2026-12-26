from h import *

P = parts()
al = pick()
# tails on each side, known by the decision: a tail that reached its usual size (or any size) before td
tl = s[NB(P["tail"]) & NB(P["both"])][["e", "w", "cid", "oi", "tsig", "t1", "sport"]]


def count(d, same, by="tsig"):
    g = tl.copy()
    g["k"] = g.cid * 2 + (g.oi if same else 1 - g.oi)
    g = g.sort_values(by, kind="stable")
    ks = g.k.to_numpy()
    o = np.argsort(ks, kind="stable")
    K = ks[o]
    TT = g[by].to_numpy()[o]
    WW = g.w.to_numpy()[o]
    dk = (d.cid * 2 + d.oi).to_numpy()
    lo = np.searchsorted(K, dk)
    hi = np.searchsorted(K, dk, side="right")
    td = d.td.to_numpy()
    return np.array([len(set(WW[a : a + np.searchsorted(TT[a:b], t, side="right")])) for a, b, t in zip(lo, hi, td)])


s["nf"] = 0
s["na_"] = 0
cand = NB(pick(size=None, edge=None, drop=None))
d = s[cand]
s.loc[cand, "nf"] = count(d, True)
s.loc[cand, "nag"] = count(d, False, "t1")
s["nag"] = s.nag.fillna(0)
print(s[al].nf.value_counts().head(), s[al].nag.value_counts().head())
idea(21, "2+ / 3+ tails", {k: V(x=s.nf >= k) for k in (2, 3, 4)})
idea(22, "Skip if a tail opposes", {"none against": V(x=s.nag == 0)})
idea(23, "More for than against", {"net>=1": V(x=s.nf > s.nag), "net>=2": V(x=s.nf > s.nag + 1)})
r = s.stake / s.med


def conv(k, col):  # decided when the stake reaches k x usual
    return s[col].notna() & ((s[col] - s.tsig) <= 1800)


idea(24, "Conviction", {"2x": V(x=conv(2, "t2x")), "5x": V(x=conv(5, "t5x"))})
idea(25, "Drop the size check", {"drop": V(size=None)})
fd = (s.wn >= 50) & (s.wz < -1.96) & (s.wpnl < 0)
f = dd(s[NB(fd & (s.rn >= 20) & (s.cp < 0) & s.usual_ok & (s.wboth <= 0.1) & ~here)]).copy()
f["oi"] = 1 - f.oi
q = Q(f.cid, f.oi, f.td)
f["bid"] = rt(q[:, 0])
f = f[(f.bid > 0.01) & (f.bid < 0.985)]
x = F(f.cid, f.oi, f.td, f.bid, f.gs)
f["touch"] = ~np.isnan(x[:, 0])
f["thru"] = ~np.isnan(x[:, 1])
f["close"] = 1 - f.close
f["payout"] = 1 - f.payout
f["clv"] = 100 * (f.close - f.bid)
f["roi"] = f.payout / f.bid - 1
idea(26, "Bet against losers", {"all": f, "z<-3": f[f.wz < -3], "z<-4, $50+": f[(f.wz < -4) & (f.med >= 50)]})
fk = s[NB(fd)][["cid", "oi", "tsig"]]
fk["k"] = fk.cid * 2 + fk.oi
ft = fk.groupby("k").tsig.min()
s["fadehere"] = (s.cid * 2 + s.oi).map(ft).fillna(4e9) <= s.td
s["fadeopp"] = (s.cid * 2 + 1 - s.oi).map(ft).fillna(4e9) <= s.td
idea(27, "Skip a side fades hold", {"skip": V(x=~s.fadehere), "fades opposite": V(x=s.fadeopp & ~s.fadehere)})


# copycats: wallets whose picks overlap >50% with a better-rated one in the look-back
def cop():
    c = duckdb.connect("base.db", read_only=True)
    a = s[al][["e", "w", "wz"]].drop_duplicates(["e", "w"])
    c.register("a", a)
    bad = set()
    q = c.sql("""with p as (select a.e,a.w,a.wz,k.tid from a join kp k on k.w=a.w and k.gs<a.e and k.gs>=a.e-90*86400), n as (select e,w,count(*) n from p group by all)
     select x.e,x.w from p x join p y on x.e=y.e and x.tid=y.tid and x.w<>y.w and y.wz>x.wz join n on n.e=x.e and n.w=x.w group by x.e,x.w,y.w,n.n having count(*)>0.5*n.n""").df()
    return set(map(tuple, q.values))


bad = cop()
print("copycats", len(bad))
ew = pd.Series(list(zip(s.e, s.w)), index=s.index)
isb = ew.isin(bad)
idea(28, "Drop copycats", {"drop": V(x=~isb)})
idea(
    29,
    "Tail paid the ask",
    {"taker>=50%": V(x=s.tkshare >= 0.5), "taker>=99%": V(x=s.tkshare >= 0.99), "rested": V(x=s.tkshare < 0.5)},
)
idea(
    30,
    "Price range",
    {
        "20-80": V(x=s.bid.between(0.2, 0.8)),
        "30-70": V(x=s.bid.between(0.3, 0.7)),
        "40-60": V(x=s.bid.between(0.4, 0.6)),
    },
)
idea(31, "Favourites / underdogs", {"fav": V(x=s.bid >= 0.5), "dog": V(x=s.bid < 0.5)})
b = BASE[BASE.gs < CUT]
g = b[b.thru].groupby("sport").clv.agg(["mean", "count"])
g2 = b[b.thru].groupby("mt").clv.agg(["mean", "count"])
print(g[g["count"] > 150].sort_values("mean").to_string())
print(g2)
good = set(g[(g["count"] >= 100) & (g["mean"] > b[b.thru].clv.mean())].index)
idea(
    32,
    "Sports by tuning result",
    {
        "above average": V(x=s.sport.isin(good)),
        "top 5": V(x=s.sport.isin(g[g["count"] >= 100]["mean"].nlargest(5).index)),
    },
)
print(good)
idea(33, "No spreads", {"x": V(x=s.mt != "spreads")})
idea(34, "No totals", {"x": V(x=s.mt != "totals")})
ES = s.sport.str.contains(
    "cs2|dota|lol|val|codmw|mlbb|r6|sc2|ow|hok|rl|wildrift|pubg", na=False
) & ~s.sport.str.contains("^mls|^col|world", na=False)
print(sorted(s[ES].sport.unique()))
print(s[al].sport.value_counts().head(40).to_dict())
idea(35, "Esports only", {"x": V(x=ES)})
US = s.sport.isin(["nba", "nfl", "cfb", "cbb", "mlb", "nhl", "wnba", "cwbb", "kbo", "npb", "cfl"])
TN = s.sport.isin(["atp", "wta", "itf", "challenger"])
other = s.sport.isin(["ufc", "cricket", "ipl", "boxing", "golf"])
SOC = ~(US | TN | ES | other)
idea(36, "No soccer", {"x": V(x=~SOC)})
idea(37, "No college", {"x": V(x=~s.sport.isin(["cfb", "cbb", "cwbb"]))})
h = (s.gs - s.td) / 3600
idea(38, "Late only", {k: V(x=h <= k) for k in (1, 2, 6, 12)})
idea(39, "Early only", {k: V(x=h >= k) for k in (6, 12, 24)})
idea(40, "Main moneylines only", {"x": V(x=s.mt == "moneyline")})
s[["nf", "nag", "fadehere", "fadeopp"]].assign(es=ES, soc=SOC, us=US, tn=TN, h=h, copy=isb).to_pickle("X.pkl")
json.dump(R, open("r2.json", "w"), default=float)
