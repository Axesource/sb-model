"""How fast a tail's edge fades: for every pre-game buy by a tail or lighter tail in the last 90 days, the market
price just before the trade, then +5 minutes, +30 minutes, +2 hours, at our next nightly run (10:00 UTC, 5 AM
Toronto) and at the pre-game close. Read-only: nothing is written to the database.

    python -m sbmodel.edgedecay probe     # what the price-history endpoints return (debugging)
    python -m sbmodel.edgedecay measure   # the measurement; writes out/edge_trades.csv.gz and out/edge_summary.json
"""
from __future__ import annotations

import json
import logging
import sys
import time

import httpx

from . import config, db
from .client import PolymarketClient

log = logging.getLogger("sbmodel.edgedecay")

OUT = "out"


# ---- probe ---------------------------------------------------------------------------------------------------

def _spacing(pts):
    ts = sorted(int(p["timestamp"]) for p in pts)
    gaps = [b - a for a, b in zip(ts, ts[1:])]
    if not gaps:
        return {}
    gaps.sort()
    return {"n": len(ts), "first": ts[0], "last": ts[-1], "gap_min": gaps[0], "gap_med": gaps[len(gaps) // 2],
            "gap_max": gaps[-1]}


def probe(conn, client: PolymarketClient) -> None:
    spec = client.data("/v2/openapi.json")
    for path in ("/v2/prices-history", "/v2/activity"):
        op = (spec.get("paths", {}).get(path) or {}).get("get") or {}
        print("==", path, (op.get("description") or op.get("summary") or "")[:400])
        for prm in op.get("parameters", []):
            if "$ref" in prm:
                node = spec
                for part in prm["$ref"].lstrip("#/").split("/"):
                    node = node.get(part, {})
                prm = node
            print("  param", json.dumps({k: prm.get(k) for k in ("name", "in", "description")}),
                  json.dumps(prm.get("schema"))[:300])
    rows = conn.execute(
        """WITH tw AS (SELECT src.id FROM scores s JOIN sources src USING (wallet)
                       WHERE s.day = (SELECT max(day) FROM scores) AND s.role IN ('tail', 'light_tail'))
           SELECT t.token_id, extract(epoch FROM m.game_start)::bigint AS gs, p.first_at, p.lag_price, p.close_price
           FROM picks p JOIN tw ON tw.id = p.wallet_id JOIN tokens t ON t.id = p.token
           JOIN markets m ON m.condition_id = t.condition_id
           WHERE m.market_type = 'moneyline' AND m.game_start < now() - interval '2 days' AND p.close_price IS NOT NULL
             AND p.buy_usdc > 50000
           ORDER BY (extract(epoch FROM m.game_start) - p.first_at) DESC LIMIT 2""").fetchall()
    conn.commit()
    for r in rows:
        gs, first = int(r["gs"]), int(r["first_at"])
        print("== token", r["token_id"][:12], "hours before start", round((gs - first) / 3600, 1),
              "db lag", r["lag_price"], "db close", r["close_price"])
        for bucket, start in ((60, first - 3600), (60, gs - 14 * 86400), (300, gs - 14 * 86400), (60, gs - 7200)):
            t0 = time.time()
            body = client.data("/v2/prices-history", token_id=r["token_id"], start=start, end=gs + 1,
                               bucket_seconds=bucket)
            page = body.get("data") or []
            print(f"  data-api bucket={bucket} span_h={round((gs + 1 - start) / 3600, 1)} first page rows={len(page)} "
                  f"keys={sorted(body)} pagination={body.get('pagination')} sample={page[:2]} "
                  f"secs={round(time.time() - t0, 2)}")
            pts = client.price_history(r["token_id"], start, gs + 1, bucket)
            print("   all pages:", _spacing(pts), "last points:", sorted(pts, key=lambda p: int(p["timestamp"]))[-3:])
        for fid in (1, 5):
            try:
                resp = httpx.get("https://clob.polymarket.com/prices-history",
                                 params={"market": r["token_id"], "startTs": first - 3600, "endTs": gs + 1,
                                         "fidelity": fid}, timeout=30)
                h = (resp.json() or {}).get("history") or []
                print(f"  clob fidelity={fid} status={resp.status_code} n={len(h)} first={h[:2]} last={h[-2:]}")
            except Exception as e:  # noqa: BLE001
                print("  clob failed:", e)
    w = conn.execute("""SELECT s.wallet FROM scores s WHERE s.day = (SELECT max(day) FROM scores)
                        AND s.role = 'tail' ORDER BY s.rating DESC LIMIT 1""").fetchone()["wallet"]
    conn.commit()
    body = client.data("/v2/activity", user=w, type="TRADE", limit=3, sort_by="TIMESTAMP", sort_direction="DESC")
    print("== activity newest rows:", json.dumps(body.get("data"), default=str)[:1500])
    print("   now:", int(time.time()))


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    conn = db.connect()
    client = PolymarketClient()
    mode = argv[0] if argv else "measure"
    import os
    os.makedirs(OUT, exist_ok=True)
    if mode == "probe":
        probe(conn, client)
        with open(f"{OUT}/probe.txt", "w") as f:
            f.write("artifact test\n")
    log.info("API calls: %d", client.calls)


if __name__ == "__main__":
    main()
