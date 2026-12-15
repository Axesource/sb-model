"""Backfill price history for every scored market that has started (read-only on the database).

The database has a closing price for only ~29% of picks: the live fetch asks for 1-minute buckets on short
windows, which Polymarket keeps ~15 days, and 5-minute buckets, kept ~60 days. Hourly buckets go back further.
Per market this reads outcome 0's history at the finest width still served (5 min, else 1 hour) and writes:

  mkt_prices   close (last point before the start) and the price at each whole hour of the last 72 hours before
               the start, under two readings of a bucket's timestamp: "s" = the price as of the timestamp, and
               "e" = only buckets that ended by then (no look-ahead even if a bucket's price is its last trade).
  pick_prices  each pick's price 10 minutes after its first buy (the live "lagged" price) under both readings.

Outcome 1's prices are 1 - outcome 0's (checked on a sample: mirror_gap). Diagnostics go to the log.
"""
from __future__ import annotations

import bisect
import csv
import gzip
import json
import time
from concurrent.futures import ThreadPoolExecutor

from .common import DATA_API, OUT, Http, connect_readonly, emit, paged, shard_args

HOURS = 72
LAG = 600
FIVE_MIN_DAYS = 58   # 5-minute buckets are served about 60 days back


def series(http: Http, tok: str, start: int, end: int, now: int, gs: int):
    widths = (3600,) if gs < now - FIVE_MIN_DAYS * 86400 else (300, 3600)
    for b in widths:
        pts = paged(http, DATA_API + "/v2/prices-history",
                    {"token_id": tok, "start": start, "end": end, "bucket_seconds": b})
        # Polymarket fills the window's last, unfinished bucket (the one holding `end`), and one extra point it
        # appends near `end`, with the price at request time, not at that time: fetched after the game settled, a
        # window ending at the start gets the result (0 or 1) stamped at the start. Keep only buckets that had
        # ended by `end`.
        pts = sorted((int(p["timestamp"]), float(p["price"])) for p in pts
                     if p.get("timestamp") is not None and p.get("price") is not None
                     and int(p["timestamp"]) + b <= end)
        if pts:
            return b, pts
    return None, []


def at(ts: list[int], px: list[float], t: int, b: int, ended: bool):
    """Last price at or before t; with ended, only buckets whose end (ts + b) is at or before t."""
    i = bisect.bisect_right(ts, t - (b if ended else 0)) - 1
    return px[i] if i >= 0 else None


def main():
    shard, of = shard_args()
    conn = connect_readonly()
    markets = conn.execute(
        """SELECT m.condition_id, extract(epoch FROM m.game_start)::bigint AS gs,
                  max(t.token_id) FILTER (WHERE t.outcome_index = 0) AS tok0,
                  max(t.token_id) FILTER (WHERE t.outcome_index = 1) AS tok1
           FROM markets m JOIN tokens t ON t.condition_id = m.condition_id
           WHERE m.game_start < now() - interval '30 minutes' AND mod(abs(hashtext(m.condition_id)::bigint), %s) = %s
             AND EXISTS (SELECT 1 FROM tokens tk JOIN picks p ON p.token = tk.id
                         WHERE tk.condition_id = m.condition_id)
           GROUP BY m.condition_id, m.game_start""", (of, shard)).fetchall()
    picks = conn.execute(
        """SELECT p.wallet_id, p.token, t.condition_id, t.outcome_index, p.first_at
           FROM picks p JOIN tokens t ON t.id = p.token
           WHERE mod(abs(hashtext(t.condition_id)::bigint), %s) = %s AND p.first_at IS NOT NULL""", (of, shard)).fetchall()
    conn.close()
    by_cond: dict[str, list] = {}
    for w, tok, cond, oi, first in picks:
        by_cond.setdefault(cond, []).append((w, tok, oi, int(first)))
    emit("PRICES_START", {"shard": shard, "of": of, "markets": len(markets), "picks": len(picks)})

    http = Http(14)
    now = int(time.time())
    t0 = time.time()

    def work(m):
        cond, gs, tok0, tok1 = m
        gs = int(gs)
        firsts = [f for _, _, _, f in by_cond.get(cond, [])]
        start = min(max(min(firsts, default=gs) - 3600, gs - 14 * 86400), gs - (HOURS + 1) * 3600)
        b, pts = series(http, tok0, start, gs + 1, now, gs)
        return cond, gs, tok0, tok1, b, pts

    OUT.mkdir(parents=True, exist_ok=True)
    fm = gzip.open(OUT / f"mkt_prices_{shard}.csv.gz", "wt", newline="")
    fp = gzip.open(OUT / f"pick_prices_{shard}.csv.gz", "wt", newline="")
    wm, wp = csv.writer(fm), csv.writer(fp)
    wm.writerow(["condition_id", "bucket", "n", "first_ts", "close_s", "close_e", "close_ts", "hours_s", "hours_e"])
    wp.writerow(["wallet_id", "token", "lag_s", "lag_e"])
    stats = {"markets": 0, "empty": 0, "b300": 0, "b3600": 0}
    mirror = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for i, (cond, gs, tok0, tok1, b, pts) in enumerate(pool.map(work, markets)):
            stats["markets"] += 1
            if not pts:
                stats["empty"] += 1
                wm.writerow([cond, "", 0, "", "", "", "", "", ""])
                continue
            stats[f"b{b}"] = stats.get(f"b{b}", 0) + 1
            ts = [p[0] for p in pts]
            px = [p[1] for p in pts]
            close_s = at(ts, px, gs - 1, b, False)
            close_e = at(ts, px, gs, b, True)
            j = bisect.bisect_right(ts, gs - 1) - 1
            top = gs - gs % 3600
            hs = [at(ts, px, top - k * 3600, b, False) for k in range(HOURS + 1)]
            he = [at(ts, px, top - k * 3600, b, True) for k in range(HOURS + 1)]
            r4 = lambda v: "" if v is None else round(v, 4)  # noqa: E731
            wm.writerow([cond, b, len(pts), ts[0], r4(close_s), r4(close_e), ts[j] if j >= 0 else "",
                         ";".join(str(r4(v)) for v in hs), ";".join(str(r4(v)) for v in he)])
            for w, tok, oi, first in by_cond.get(cond, []):
                ls = at(ts, px, min(first + LAG, gs - 1), b, False)
                le = at(ts, px, min(first + LAG, gs), b, True)
                if oi == 1:
                    ls = None if ls is None else 1 - ls
                    le = None if le is None else 1 - le
                wp.writerow([w, tok, r4(ls), r4(le)])
            # Mirror check on a sample: outcome 1's own history against 1 - outcome 0's.
            if tok1 and len(mirror) < 40 and i % 97 == 0:
                b1, p1 = series(http, tok1, ts[0], gs + 1, now, gs)
                if p1 and b1 == b:
                    d1 = dict(p1)
                    gaps = [abs(p + d1[t] - 1) for t, p in pts if t in d1]
                    if gaps:
                        mirror.append(sum(gaps) / len(gaps))
            if (i + 1) % 2000 == 0:
                emit("PRICES_PROGRESS", {"shard": shard, "done": i + 1, "of": len(markets),
                                         "minutes": round((time.time() - t0) / 60, 1), "calls": http.calls})
    fm.close()
    fp.close()
    stats["mirror_gap_mean"] = round(sum(mirror) / len(mirror), 4) if mirror else None
    stats["mirror_samples"] = len(mirror)
    stats["calls"] = http.calls
    stats["minutes"] = round((time.time() - t0) / 60, 1)
    emit("PRICES_DONE", {"shard": shard, **stats})

    # Bucket timestamp semantics, on a few recent markets: is an hourly point the price at its timestamp
    # (matches the 5-minute series at ts) or at the bucket's end (matches it at ts + 55 min)?
    if shard == 0:
        recent = [m for m in markets if int(m[1]) > now - 10 * 86400][:15]
        out = []
        for cond, gs, tok0, _ in recent:
            gs = int(gs)
            h = sorted((int(p["timestamp"]), float(p["price"])) for p in paged(
                http, DATA_API + "/v2/prices-history",
                {"token_id": tok0, "start": gs - 48 * 3600, "end": gs + 1, "bucket_seconds": 3600}))
            f = sorted((int(p["timestamp"]), float(p["price"])) for p in paged(
                http, DATA_API + "/v2/prices-history",
                {"token_id": tok0, "start": gs - 48 * 3600, "end": gs + 1, "bucket_seconds": 60}))
            if not h or not f:
                continue
            fts, fpx = [p[0] for p in f], [p[1] for p in f]
            d_start = [abs(p - at(fts, fpx, t, 60, False)) for t, p in h if at(fts, fpx, t, 60, False) is not None]
            d_end = [abs(p - at(fts, fpx, t + 3540, 60, False)) for t, p in h
                     if t + 3540 < gs and at(fts, fpx, t + 3540, 60, False) is not None]
            out.append({"n": len(h), "ts_mod_3600": sorted({t % 3600 for t, _ in h})[:3],
                        "gap_at_ts": round(sum(d_start) / max(len(d_start), 1), 5),
                        "gap_at_end": round(sum(d_end) / max(len(d_end), 1), 5),
                        "f_ts_mod_60": sorted({t % 60 for t in fts})[:3]})
        emit("BUCKETS", out)


if __name__ == "__main__":
    main()
