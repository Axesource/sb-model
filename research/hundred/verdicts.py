import json, numpy as np
from scipy.stats import norm

R = []
for f in ("r1", "r2", "r3", "r4", "r5f", "r7"):
    x = json.load(open(f + ".json"))
    R += x["R"] if isinstance(x, dict) else x
rows = []
for r in R:
    v = r["res"][r["best"]]
    a, b = v["tune"], v["check"]
    rows.append(
        [r["id"], r["name"], r["best"], a["n"], b["n"]]
        + [z for p in (a, b) for h in ("thru", "touch") for z in (p[h]["d"], p[h]["t"])]
    )
p = np.array([norm.sf(r[10] if r[10] == r[10] else -9) for r in [[*x[:5], 0, 0, 0, 0, x[9], x[10]] for x in rows]])
o = np.argsort(p)
m = len(p)
k = np.arange(1, m + 1)
ok = np.where(p[o] <= 0.10 * k / m)[0]
thr = p[o][ok[-1]] if len(ok) else 0
print("ideas", m, "p cut", thr)
for r, pp in zip(rows, p):
    td, tt, xd, xt, cd, ct, yd, yt = r[5:]
    v = "HOLDS" if td > 0 and tt > 0 and pp <= thr and cd > 0 else ("HINT" if td > 0 and cd > 0 else "NO")
    print(
        f"{str(r[0]):5}{v:6}{r[1][:38]:40}{r[2][:18]:19} tune d{td:+.2f} t{tt:+.1f} | check d{cd:+.2f} t{ct:+.1f} | touch t{xt:+.1f} {yt:+.1f}"
    )
