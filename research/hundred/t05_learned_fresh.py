from h import *
import time
from sklearn.ensemble import HistGradientBoostingRegressor as HR, HistGradientBoostingClassifier as HC
from sklearn.linear_model import RidgeCV
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline

D = pd.read_pickle("D.pkl")
D = D[(D.agb <= 7200) & (D.aga <= 7200) & (D.vol >= 500)].sort_values(["td", "w", "tid"]).reset_index(drop=True)
print("fresh", len(D), D.base.sum())
mid = (D.bid + D.ask) / 2
G = lambda s_: s_.astype(float).replace([np.inf, -np.inf], np.nan)
X = pd.DataFrame(
    {
        "bid": D.bid,
        "spread": D.ask - D.bid,
        "edge": D.edge.clip(-0.3, 0.5),
        "drop": D.drop_.clip(-0.3, 0.3),
        "gap": (D.entry - mid).clip(-0.2, 0.2),
        "cp": (D.cp * D.rn / (D.rn + 50)).clip(-0.2, 0.3),
        "lp": (D.lp * D.rn / (D.rn + 50)).clip(-0.2, 0.3),
        "rn": np.log(D.rn),
        "zl": (D.rlc / (D.sdl / np.sqrt(D.rn))).clip(-5, 10),
        "wz": D.wz.clip(0, 12),
        "wn": np.log(D.wn),
        "wlc": D.wlc.clip(-3, 10),
        "mk": D.wmk,
        "both": D.wboth,
        "sold": D.wsold,
        "act": np.log(D.na / 90),
        "med": np.log(D.med),
        "roi": (D.wpnl / D.wstk).clip(-1, 1),
        "tks": D.tkshare,
        "h": np.log((D.gs - D.td) / 3600),
        "nl": (D.line.abs()).fillna(0).clip(0, 300),
    }
)
MKT = pd.DataFrame(
    {
        "vol": np.log1p(D.vol),
        "agb": np.log1p(D.agb.clip(0, 1e6)),
        "aga": np.log1p(D.aga.clip(0, 1e6)),
        "lastbuy": D.lastbuy,
    }
)
MOM = pd.DataFrame({"mom": D.mom.clip(-0.2, 0.2)})
IMB = pd.DataFrame({"imb": np.sign(D.imb) * np.log1p(D.imb.abs()), "imbr": (D.imb / (D.vol + 100)).clip(-1, 1)})
PAID = pd.DataFrame({"paid": (D.entry - D.lag if "lag" in D else D.entry - mid) * 0 + (D.entry - mid).clip(-0.2, 0.2)})
CON = D[["nf2", "na2", "ff2", "fa2"]]
ALL = D[["sflow", "sflow2", "zflow", "crowd"]]
top = D.sport.value_counts().index[:14]
CAT = pd.concat(
    [(D.sport == k).astype(int).rename("sp_" + k) for k in top]
    + [(D.mt == k).astype(int).rename("mt_" + k) for k in D.mt.unique()],
    axis=1,
)
ALLX = pd.concat([X, CAT, MKT, MOM, IMB, CON, ALL], axis=1)
wk = ((D.td - D.td.min()) // 604800).astype(int)
W0 = 6  # six weeks of burn-in, then refit every 2 weeks on games already started


def wfit(XX, y, mk, mask, w=None):
    out = np.full(len(D), np.nan)
    XX = G(XX).fillna(0).to_numpy()
    for k in range(W0, wk.max() + 1, 2):
        te = (wk >= k) & (wk < k + 2)
        t = D.td[te].min()
        tr = (D.gs < t) & mask
        if te.sum() == 0:
            continue
        m = mk()
        m.fit(XX[tr], y[tr])
        out[te] = m.predict_proba(XX[te])[:, 1] if hasattr(m, "predict_proba") else m.predict(XX[te])
    return out


gb = lambda: HR(
    max_iter=150, learning_rate=0.04, max_leaf_nodes=12, min_samples_leaf=300, l2_regularization=20, random_state=0
)
gc = lambda: HC(
    max_iter=150, learning_rate=0.04, max_leaf_nodes=12, min_samples_leaf=300, l2_regularization=20, random_state=0
)
rd = lambda: make_pipeline(StandardScaler(), RidgeCV([10, 100, 1000, 10000]))
y = D.clv.clip(-20, 20).to_numpy()
yes = np.ones(len(D), bool)
ps = {}
CORE = pd.concat([X, CAT], axis=1)
ps["73 ridge"] = wfit(CORE, y, rd, yes)
ps["74 trees"] = wfit(CORE, y, gb, yes)
ps["75 P(fill)"] = wfit(pd.concat([CORE, MKT], axis=1), D.thru.to_numpy().astype(int), gc, yes)
ps["76 clv|fill trees"] = wfit(CORE, y, gb, D.thru)
ps["76 clv|fill ridge"] = wfit(CORE, y, rd, D.thru)
C76 = CORE
ps["77 +momentum"] = wfit(pd.concat([CORE, MKT, MOM], axis=1), y, gb, D.thru)
ps["78 +flow"] = wfit(pd.concat([CORE, MKT, MOM, IMB], axis=1), y, gb, D.thru)
ps["79 +bettor paid"] = wfit(
    pd.concat([CORE, MKT, MOM, IMB, (D.entry - D.bid).rename("paid").to_frame()], axis=1), y, gb, D.thru
)
ps["80 +consensus"] = wfit(pd.concat([CORE, MKT, MOM, IMB, CON], axis=1), y, gb, D.thru)
ps["82 +all flow"] = wfit(ALLX, y, gb, D.thru)
ps["82 ridge all"] = wfit(ALLX, y, rd, D.thru)
ps["82 touch-fit"] = wfit(ALLX, y, gb, D.touch)
for k, v in ps.items():
    D[k] = v
ok = wk >= W0
D["ob"] = D.bid
Bm = D[ok & D.base]
print("model period base")
B_ = ev1(Bm, Bm)
print({p: (B_[p]["n"], round(B_[p]["thru"]["clv"], 3), round(B_[p]["touch"]["clv"], 3)) for p in B_})
E_ = D[ok]
n = len(Bm)
from scipy.stats import spearmanr

for i, (k) in enumerate(ps):
    if "P(fill)" in k:
        continue
    f = E_[E_.thru]
    print(
        k,
        "rank corr on strict fills: tune %.3f check %.3f"
        % tuple(spearmanr(per(f, p)[k], per(f, p).clv)[0] for p in ("tune", "check")),
    )


def top_(k, q, b=E_):
    t = b[b.gs < CUT][k].quantile(1 - q)
    return b[b[k] >= t]


for k in ps:
    if k.startswith("75"):
        sc = E_["76 clv|fill trees"] * E_[k]
        E2 = E_.assign(sc=sc)
        idea(75, "fill x CLV, top 20%", {"20%": top_("sc", 0.2, E2)}, Bm)
        continue
    idea(int(k[:2]), k, {"top 20%": top_(k, 0.2)}, Bm)
k = "82 +all flow"
idea(84, "Top shares of best model", {f"{int(100 * q)}%": top_(k, q) for q in (0.02, 0.05, 0.1, 0.2, 0.3)}, Bm)
r = E_[E_["82 ridge all"].notna()]
idea(84.5, "same, ridge", {f"{int(100 * q)}%": top_("82 ridge all", q) for q in (0.02, 0.05, 0.1, 0.2)}, Bm)
a = E_.copy()
c = a.ask + a.fee.fillna(0.05).clip(0, 0.07) * a.ask * (1 - a.ask)
a["need"] = 100 * (c - a.bid)
pred = a["73 ridge"]
tk = a.copy()
tk["clv"] = 100 * (tk.close - c)
tk["roi"] = tk.payout / c - 1
tk["touch"] = tk["thru"] = True
idea(83, "Take when model beats ask+fee", {f"by {m}c": tk[a["74 trees"] - a.need > m] for m in (-0.5, 0, 0.5)}, Bm)
D.to_pickle("D2f.pkl")
json.dump(R, open("r5f.json", "w"), default=float)
