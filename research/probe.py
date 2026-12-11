"""Which Polymarket endpoints still return price history for older games? (Most games before 30 Nov have no
closing price in the database: the Data API's 1-5 minute history came back empty for them.)"""
from __future__ import annotations

import json

from .common import CLOB_API, DATA_API, Http, connect_readonly, emit

SAMPLE = """
WITH t AS (
    SELECT p.token, tk.token_id, tk.condition_id, extract(epoch FROM m.game_start)::bigint AS gs,
           min(p.first_at) AS first, coalesce(pf.n_points, -1) AS n_points, m.sport, m.market_type,
           date_trunc('week', m.game_start) AS wk,
           row_number() OVER (PARTITION BY date_trunc('week', m.game_start), coalesce(pf.n_points, -1) > 0
                              ORDER BY md5(tk.token_id)) AS rn
    FROM picks p JOIN tokens tk ON tk.id = p.token JOIN markets m ON m.condition_id = tk.condition_id
    LEFT JOIN price_fetches pf ON pf.token = p.token
    WHERE m.game_start < now() - interval '1 day'
    GROUP BY p.token, tk.token_id, tk.condition_id, m.game_start, pf.n_points, m.sport, m.market_type
)
SELECT token_id, condition_id, gs, first, n_points, sport, market_type, wk::date AS wk
FROM t WHERE rn <= 2 ORDER BY wk, n_points
"""


def points(body) -> list:
    if isinstance(body, dict):
        for k in ("history", "data", "prices"):
            if isinstance(body.get(k), list):
                return body[k]
        return []
    return body if isinstance(body, list) else []


def main():
    conn = connect_readonly()
    rows = conn.execute(SAMPLE).fetchall()
    conn.commit()
    http = Http(8)
    spec = http.get(DATA_API + "/v2/openapi.json")
    for path in ("/v2/prices-history", "/v2/trades", "/v2/activity"):
        op = ((spec.get("paths") or {}).get(path) or {}).get("get") or {}
        emit("SPEC", {"path": path, "params": [
            {k: prm.get(k) for k in ("name", "in", "description", "schema")} for prm in op.get("parameters", [])]})
    for token_id, cond, gs, first, n_points, sport, mtype, wk in rows:
        start = max(int(first) - 3600, gs - 14 * 86400)
        res = {"wk": wk, "sport": sport, "type": mtype, "db_points": n_points, "span_h": round((gs - start) / 3600)}
        for b in (60, 300, 3600, 21600):
            body = http.get(DATA_API + "/v2/prices-history",
                            {"token_id": token_id, "start": start, "end": gs + 1, "bucket_seconds": b})
            res[f"data_{b}"] = len(points(body)) if not (isinstance(body, dict) and "_status" in body) else body.get("_status")
        for f in (1, 5, 60, 720):
            body = http.get(CLOB_API + "/prices-history",
                            {"market": token_id, "startTs": start, "endTs": gs + 1, "fidelity": f})
            pts = points(body)
            res[f"clob_{f}"] = len(pts) if not (isinstance(body, dict) and "_status" in body) else body.get("_status")
            if f == 5 and pts:
                res["clob_5_first_last"] = [pts[0], pts[-1]]
        for f in (1, 60):
            body = http.get(CLOB_API + "/prices-history", {"market": token_id, "interval": "max", "fidelity": f})
            pts = points(body)
            res[f"clob_max_{f}"] = len(pts) if not (isinstance(body, dict) and "_status" in body) else body.get("_status")
            if pts:
                res[f"clob_max_{f}_range"] = [pts[0].get("t"), pts[-1].get("t")]
        body = http.get(DATA_API + "/v2/trades", {"market": cond, "limit": 5})
        res["trades_market"] = (len(body.get("data") or []) if isinstance(body, dict) and "data" in body
                                else body if isinstance(body, dict) else len(body))
        emit("PROBE", res)
    # The live order book, for the fill check (skip a side if our stake can't fill near the midpoint).
    live = conn.execute("""SELECT token_id FROM dash.sides_snap WHERE bid IS NOT NULL ORDER BY volume_24h DESC
                           NULLS LAST LIMIT 2""").fetchall()
    conn.commit()
    for (tok,) in live:
        body = http.get(CLOB_API + "/book", {"token_id": tok})
        emit("BOOK", {"keys": list(body)[:12] if isinstance(body, dict) else type(body).__name__,
                      "bids": (body.get("bids") or [])[:3] if isinstance(body, dict) else None,
                      "asks": (body.get("asks") or [])[:3] if isinstance(body, dict) else None,
                      "n_bids": len(body.get("bids") or []) if isinstance(body, dict) else None})
    emit("DONE", {"calls": http.calls})


if __name__ == "__main__":
    main()
