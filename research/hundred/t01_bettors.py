import os
from h import *

c = duckdb.connect("base.db", read_only=True)
T_ = (s.wn >= 50) & (s.wpnl > 0)
print("base", json.dumps(ev1(BASE), default=float)[:900])
trk = pd.read_csv(os.environ["TRACKED_CSV"])
col = [k for k in trk.columns if "wallet" in k.lower() or "address" in k.lower()][0]
c2 = duckdb.connect()
c2.register("t", pd.DataFrame({"a": trk[col].astype(str).str.lower()}))
tr = set(c2.sql("select (hash(a)>>1)::bigint from t").df().iloc[:, 0])
s["trk"] = s.w.isin(tr)
base0 = parts()["tail"]
idea(
    1, "All tape wallets vs tracked", {"only tracked": V(tail=base0 & s.trk), "only untracked": V(tail=base0 & ~s.trk)}
)
idea(2, "Luck bar", {z: V(tail=T_ & (s.wz > z)) for z in (1.0, 2.5, 3, 4)})


# lookbacks: other windows' overall and cell records
def look(L):
    a = c.sql(f"select e,w,n,z,pnl,both_,sold from ws{L}").df()
    r = c.sql(f"select e,w,sport,mt,n,cp from rs{L}").df()
    x = (
        s[["e", "w", "sport", "mt"]]
        .merge(a, how="left", on=["e", "w"])
        .merge(r, how="left", on=["e", "w", "sport", "mt"], suffixes=("", "r"))
    )
    x.index = s.index
    fair = s.entry * (1 + x.cp * x.nr / (x.nr + 50))
    return V(
        tail=(x.n >= 50) & (x.z > 1.96) & (x.pnl > 0),
        rec=x.nr >= 20,
        clv=x.cp > 0,
        both=x.both_ <= 0.1,
        sold=x.sold <= 0.1,
        edge=fair / s.bid - 1 > 0,
    )


idea(3, "Look-back days", {L: look(L) for L in (30, 60, 180)})
f2 = s.entry * (1 + s.cpe * s.rn / (s.rn + 50))
idea(4, "Recent bets weigh more", {"hl30": V(tail=base0 & (s.lcw > 0), clv=s.cpe > 0, edge=f2 > s.bid)})
idea(5, "Overall bets needed", {n: V(tail=base0 & (s.wn >= n)) for n in (100, 200, 400)})
idea(6, "Bets needed in sport and type", {n: V(rec=s.rn >= n) for n in (50, 100, 200)})


def fairv(cp, K):
    return V(clv=cp > 0, edge=s.entry * (1 + cp * s.rn / (s.rn + K)) > s.bid)


idea(7, "Prior bets", {K: fairv(s.cp, K) for K in (100, 200, 500)})
ov = s.wlc / 100 / s.wstk.mul(0).add(0.5)  # overall lagged CLV as a share of a 50c price
sh = (s.cp * s.rn + 50 * ov) / (s.rn + 50)
idea(
    8,
    "Shrink to overall CLV",
    {
        "50": V(clv=sh > 0, rec=s.rn >= 20, edge=s.entry * (1 + sh) > s.bid),
        "50,no min": V(clv=sh > 0, rec=s.rn >= 1, edge=s.entry * (1 + sh) > s.bid),
    },
)
idea(
    9,
    "Copyable CLV in fair price",
    {
        "lag": fairv(s.lp, 50),
        "lag, lag>0.5%": V(clv=s.lp > 0.005, edge=s.entry * (1 + s.lp * s.rn / (s.rn + 50)) > s.bid),
        "lag>2%": V(clv=s.lp > 0.02, edge=s.entry * (1 + s.lp * s.rn / (s.rn + 50)) > s.bid),
    },
)
idea(10, "Trimmed or median CLV", {"trim": fairv(s.cpt, 50), "median": fairv(s.cpm, 50)})
zc = s.cp / (s.sdp / np.sqrt(s.rn))
zl = s.rlc / (s.sdl / np.sqrt(s.rn))
idea(
    11,
    "Cell record clears luck",
    {f"entry z>{z}": V(clv=zc > z) for z in (1, 1.96, 3)}
    | {f"lag z>{z}": V(clv=(s.cp > 0) & (zl > z)) for z in (1, 1.96, 3)},
)
idea(12, "Drop must-be-up-money", {"drop": V(tail=(s.wn >= 50) & (s.wz > 1.96))})
idea(13, "Leave out order-resters", {m: V(tail=base0 & (s.wmk <= m)) for m in (0.25, 0.5, 0.75)})
idea(14, "Stake-weighted CLV", {"w": fairv(s.cpw, 50)})
idea(15, "Both-sides habit", {b: V(both=s.wboth <= b) for b in (0.05, 0.2, 1)})
idea(16, "Selling habit", {b: V(sold=s.wsold <= b) for b in (0.02, 0.05, 0.2, 1)})
from math import erf

pv = 0.5 * (1 - np.vectorize(erf)(s.wz.fillna(0) / np.sqrt(2)))
u = s.assign(pv=pv).drop_duplicates(["e", "w"])
nall = c.sql("select e,count(*) m from ws90 where n>=50 group by 1").df().set_index("e").m
thr = {}
for e, g in u[(u.wn >= 50)].groupby("e"):
    p = np.sort(g.pv.values)
    k = np.arange(1, len(p) + 1)
    ok = np.where(p <= 0.05 * k / nall[e])[0]
    thr[e] = p[ok[-1]] if len(ok) else -1
idea(17, "False-discovery pick of tails", {"5%": V(tail=base0 & (pv <= s.e.map(thr)))})
idea(18, "Positive in both halves", {"both": V(tail=base0 & (s.h1 > 0) & (s.h2 > 0))})
idea(19, "Big bettors only", {m: V(tail=base0 & (s.med >= m)) for m in (100, 500, 1000)})
idea(20, "Leave out very busy wallets", {m: V(tail=base0 & (s.na / 90 <= m)) for m in (5, 20, 50)})
json.dump(R, open("r1.json", "w"), default=float)
