from sim import *
import json, sys

s = pd.read_pickle("S2.pkl").reset_index(drop=True)
s["cell"] = s.sport.astype(str) + "|" + s.mt.astype(str)
NB = lambda k: np.asarray(k.fillna(False) if hasattr(k, "fillna") else k, dtype=bool)
here = s.t0o.fillna(4e9) <= s.td


def parts(**o):
    d = dict(
        tail=(s.wn >= 50) & (s.wz > 1.96) & (s.wpnl > 0),
        rec=s.rn >= 20,
        clv=s.cp > 0,
        both=s.wboth <= 0.1,
        sold=s.wsold <= 0.1,
        here=~here,
        size=s.usual_ok,
        edge=s.edge > 0,
        drop=s.drop_ >= -0.05,
    )
    d.update(o)
    return d


def pick(**o):
    m = np.ones(len(s), bool)
    for k in parts(**o).values():
        if k is not None:
            m &= NB(k)
    return m


def dd(d):
    return d.sort_values(["td", "w"]).drop_duplicates("tid")


def fills(d, how="thru", clv="clv"):
    x = d[d[how]]
    return x[clv].to_numpy(), x.ev.to_numpy(), x.roi.to_numpy() * 100


def diff(v, ev, b, eb):
    if len(v) < 30:
        return np.nan, np.nan
    dv, db = v.mean(), b.mean()
    r = (
        pd.concat([pd.Series((v - dv) / len(v), index=ev), pd.Series(-(b - db) / len(b), index=eb)])
        .groupby(level=0)
        .sum()
    )
    return dv - db, np.sqrt((r**2).sum())


BASE = dd(s[pick()])
R = []


def per(d, p):
    return d[d.gs < CUT] if p == "tune" else d[d.gs >= CUT]


def ev1(d, base=BASE):
    o = {}
    for p in ("tune", "check"):
        x, b = per(d, p), per(base, p)
        r = {"n": len(x)}
        for h in ("thru", "touch"):
            v, e, roi = fills(x, h)
            bv, be, _ = fills(b, h)
            m, se = cl_mean(v, e)
            df, ds = diff(v, e, bv, be)
            rm, rs = cl_mean(roi, e)
            r[h] = dict(f=len(v), clv=m, se=se, d=df, ds=ds, t=df / ds if ds and ds > 0 else np.nan, roi=rm, rse=rs)
        o[p] = r
    return o


def idea(i, name, variants, base=BASE):
    """variants: {setting: frame}; the best on tuning (t of the gain in strict-fill CLV) is judged once on check"""
    res = {k: ev1(d, base) for k, d in variants.items()}
    best = max(res, key=lambda k: -99 if np.isnan(res[k]["tune"]["thru"]["t"]) else res[k]["tune"]["thru"]["t"])
    R.append(dict(id=i, name=name, best=str(best), res={str(k): v for k, v in res.items()}))
    print(f"#{i} {name}")
    for k, v in res.items():
        a, b = v["tune"], v["check"]
        print(
            f"  {'*' if k == best else ' '}{str(k):22} "
            + " || ".join(
                f"{p['n']:6} strict {p['thru']['clv']:+.2f} (d{p['thru']['d']:+.2f} t{p['thru']['t']:+.1f}) touch {p['touch']['clv']:+.2f} (d{p['touch']['d']:+.2f} t{p['touch']['t']:+.1f}) roi {p['touch']['roi']:+.1f}±{p['touch']['rse']:.1f}"
                for p in (a, b)
            )
        )


def V(**o):
    return dd(s[pick(**o)])
