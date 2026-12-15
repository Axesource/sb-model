"""Debugging (no writes): is a stored closing price really from before the game? For a sample of tokens whose
close came out exactly 0 or 1 (a settled result, impossible before kickoff) and a few whose close looks normal,
print the price history Polymarket serves around the stored game start at each bucket width: how many points,
the spacing between them, the price (and its point's time) at set minutes from the start, and the first minute the
series shows the result (0 or 1). A series that shows the result before the start is reading the future."""
from __future__ import annotations

import json

from .client import PolymarketClient

OFFSETS = (-240, -120, -60, -30, -10, -1, 30, 120, 240, 360)
SAMPLE = """
SELECT %(kind)s AS kind, t.token_id, m.event_slug, m.market_type, t.outcome_index, m.payouts,
       extract(epoch FROM m.game_start)::bigint AS gs, pf.close_price, pf.bucket, pf.n_points, pf.window_start,
       pf.window_end, pf.fetched_at
FROM price_fetches pf JOIN tokens t ON t.id = pf.token JOIN markets m ON m.condition_id = t.condition_id
WHERE pf.bucket = %(bucket)s AND m.sport = %(sport)s AND {cond}
ORDER BY m.game_start DESC LIMIT %(n)s
"""


def _at(pts: list[tuple[int, float]], t: int):
    best = None
    for ts, p in pts:
        if ts > t:
            break
        best = (ts, p)
    return best


def closecheck(conn, client: PolymarketClient, sport: str = "nfl") -> None:
    groups = [("bad1800", 1800, "pf.close_price IN (0, 1)", 5), ("ok1800", 1800, "pf.close_price BETWEEN 0.05 AND 0.95", 3),
              ("bad300", 300, "pf.close_price IN (0, 1)", 3), ("ok300", 300, "pf.close_price BETWEEN 0.05 AND 0.95", 2)]
    rows = []
    for kind, bucket, cond, n in groups:
        rows += conn.execute(SAMPLE.format(cond=cond), {"kind": kind, "bucket": bucket, "sport": sport, "n": n}).fetchall()
    conn.commit()
    for r in rows:
        gs = int(r["gs"])
        out = {k: r[k] for k in ("kind", "event_slug", "market_type", "outcome_index", "payouts", "close_price",
                                 "bucket", "n_points", "fetched_at")}
        out["window_h"] = round((r["window_end"] - r["window_start"]) / 3600, 1)
        # The stored fetch's own window and bucket ("same"), then a short window around the start at each width
        for b in ("same", 60, 300, 1800, 3600):
            start, end, width = ((r["window_start"], r["window_end"], r["bucket"]) if b == "same"
                                 else (gs - 12 * 3600, gs + 12 * 3600, b))
            try:
                raw = list(client.price_history(r["token_id"], start, end, width))
                pts = sorted((int(p["timestamp"]), float(p["price"])) for p in raw)
                if b == "same":
                    out["same_order_sorted"] = [int(p["timestamp"]) for p in raw] == [t for t, _ in pts]
                    out["same_beyond_end"] = sum(1 for t, _ in pts if t > end)
                    out["same_dupes"] = len(pts) - len({t for t, _ in pts})
            except Exception as e:  # noqa: BLE001
                out[b] = {"error": str(e)[:120]}
                continue
            steps = sorted({b2 - a for (a, _), (b2, _) in zip(pts, pts[1:])})
            first_result = next(((t - gs) // 60 for t, p in pts if p <= 0.01 or p >= 0.99), None)
            out[b] = {"n": len(pts), "steps": steps[:4], "first_pt_min": (pts[0][0] - gs) // 60 if pts else None,
                      "first_result_min": first_result,
                      "at": {m: (lambda x: [(x[0] - gs) // 60, x[1]] if x else None)(_at(pts, gs + 60 * m))
                             for m in OFFSETS}}
        print("CLOSECHECK " + json.dumps(out, default=str))
