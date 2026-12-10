"""Pull each wallet's trades (incrementally) and keep the ones on sports games."""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import config
from .catalogue import ensure_markets
from .client import PolymarketClient

log = logging.getLogger(__name__)

INSERT_FILL = """
INSERT INTO fills (wallet, tx_hash, token_id, side, price, size, usdc, ts, condition_id)
VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING
"""


def fetch_wallet(client: PolymarketClient, wallet: str, since_ts: int) -> tuple[list[dict], bool]:
    rows = list(client.activity(wallet, since_ts + 1, config.MAX_FILLS_PER_WALLET_RUN))
    capped = len(rows) >= config.MAX_FILLS_PER_WALLET_RUN
    return [r for r in rows if r.get("type", "TRADE") == "TRADE" and r.get("token_id")], capped


def store_wallet(conn, client: PolymarketClient, wallet: str, rows: list[dict], capped: bool) -> int:
    ensure_markets(conn, client, {r["condition_id"] for r in rows if r.get("condition_id")})
    game_ids = {r["condition_id"] for r in conn.execute(
        "SELECT condition_id FROM markets WHERE is_game AND condition_id = ANY(%s)",
        (list({r["condition_id"] for r in rows}),))}
    batch = []
    for r in rows:
        if r["condition_id"] not in game_ids:
            continue
        price, size = float(r["price"]), float(r["size"])
        usdc = float(r.get("usdc_size") or price * size)
        batch.append((wallet, r["transaction_hash"], str(r["token_id"]), r["side"].upper(),
                      price, size, usdc, int(r["timestamp"]), r["condition_id"]))
    with conn.cursor() as cur:
        for i in range(0, len(batch), 2000):  # executemany pipelines the inserts: one round trip per chunk
            cur.executemany(INSERT_FILL, batch[i:i + 2000])
    kept = len(batch)
    newest = max((int(r["timestamp"]) for r in rows), default=None)
    conn.execute("""UPDATE sources SET last_synced_ts = GREATEST(last_synced_ts, COALESCE(%s, last_synced_ts)),
                    last_sync_at = now(), sync_capped = %s WHERE wallet = %s""", (newest, capped, wallet))
    conn.commit()
    return kept


def sync_all(conn, client: PolymarketClient, limit: int | None = None, deadline: float | None = None) -> dict:
    floor = int(time.time()) - config.LOOKBACK_DAYS * 86400
    wallets = conn.execute(
        """SELECT wallet, GREATEST(last_synced_ts, %s) AS since FROM sources WHERE active
           ORDER BY last_sync_at NULLS FIRST, wallet LIMIT %s""", (floor, limit or 1_000_000)).fetchall()
    stats = {"wallets": 0, "fills": 0, "capped": 0}
    # Network in threads; one writer connection on the main thread.
    with ThreadPoolExecutor(max_workers=config.WORKERS) as pool:
        futs = {}
        for w in wallets:
            futs[pool.submit(_guarded_fetch, client, w["wallet"], w["since"], deadline)] = w["wallet"]
        for f in as_completed(futs):
            wallet = futs[f]
            try:
                res = f.result()
            except Exception as e:
                log.warning("sync %s failed: %s", wallet, e)
                continue
            if res is None:
                continue
            rows, capped = res
            stats["fills"] += store_wallet(conn, client, wallet, rows, capped)
            stats["wallets"] += 1
            stats["capped"] += int(capped)
            if stats["wallets"] % 50 == 0:
                log.info("synced %d/%d wallets, %d sports fills", stats["wallets"], len(wallets), stats["fills"])
    return stats


def _guarded_fetch(client, wallet, since, deadline):
    if deadline and time.time() > deadline:
        return None
    return fetch_wallet(client, wallet, since)

