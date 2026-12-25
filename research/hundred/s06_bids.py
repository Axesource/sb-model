from sim import *
import time

c = duckdb.connect("base.db", read_only=True)
t0 = time.time()
s = c.sql("""select s.*, closes.close0, w.n wn,w.lc wlc,w.z wz,w.pnl wpnl,w.stk wstk,w.both_ wboth,w.sold wsold,w.mk wmk,w.h1,w.h2,w.lcw,w.mpx,w.win,w.na,
 r.n rn,r.cp,r.lp,r.sdp,r.cpt,r.cpm,r.cpw,r.cpe,r.lc rlc,r.sdl from sg s join closes using(cid) left join cand90 w using(e,w) left join rs90 r on r.e=s.e and r.w=s.w and r.sport=s.sport and r.mt=s.mt
 where w.w is not null order by s.e,s.w,s.tid""").df()
print(len(s), time.time() - t0)
s["close"] = np.where(s.oi == 0, s.close0, 1 - s.close0)
s["tsig"] = s.t0.fillna(s.tl).astype("int64")
s["entry"] = s.entry0.fillna(s.entryl)
s["usual_ok"] = s.t0.notna()
s["stake0"] = np.where(s.usual_ok, np.maximum(s.med, 0), s.stake)
s["td"] = s.tsig + 1800
s = s[(s.td < s.gs - 120) & s.close.between(0.015, 0.985)].copy()
q = Q(s.cid, s.oi, s.td)
for i, k in enumerate(["bid0", "ask", "agb", "aga", "vol", "mom", "imb", "lastbuy"]):
    s[k] = q[:, i]
s["bid"] = rt(s.bid0)
s = s[(s.bid > 0.01) & (s.bid < 0.985)]
f = F(s.cid, s.oi, s.td, s.bid, s.gs)
s["ft"] = f[:, 0]
s["fs"] = f[:, 1]
s["touch"] = s.ft.notna()
s["thru"] = s.fs.notna()
s["clv"] = 100 * (s.close - s.bid)
s["clvp"] = s.close / s.bid - 1
s["roi"] = s.payout / s.bid - 1
s.to_pickle("S.pkl")
print(len(s), time.time() - t0)
