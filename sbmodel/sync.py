"""Pull each wallet's trades (incrementally) and keep the ones on sports games."""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import config
from .catalogue import parse_market, placeholder, sport_codes, store_markets
from .client import PolymarketClient

log = logging.getLogger(__name__)

INSERT_FILL = """
INSERT INTO fills (wallet, tx_hash, token_id, side, price, size, usdc, ts, condition_id)
VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING
"""


class MarketClaims:
    """Condition ids already in the catalogue or being fetched by some worker, so each is looked up once."""

    def __init__(self, known: set[str]):
        self.seen = set(known)
        self.lock = threading.Lock()

    def claim(self, ids: set[str]) -> list[str]:
        with self.lock:
            new = [c for c in ids if c not in self.seen]
            self.seen.update(new)
            return new


def fetch_wallet(client: PolymarketClient, wallet: str, since_ts: int, claims: MarketClaims | None = None):
    """Runs in a worker thread: the wallet's new trades plus catalogue rows for markets nobody has looked up."""
    rows = list(client.activity(wallet, since_ts + 1, config.MAX_FILLS_PER_WALLET_RUN))
    capped = len(rows) >= config.MAX_FILLS_PER_WALLET_RUN
    rows = [r for r in rows if r.get("type", "TRADE") == "TRADE" and r.get("token_id")]
    markets = []
    if claims is not None:
        new = claims.claim({r["condition_id"] for r in rows if r.get("condition_id")})
        codes = sport_codes(client)
        for i in range(0, len(new), 40):
            batch = new[i:i + 40]
            got = [parse_market(m, codes) for m in client.gamma_markets(batch)]
            found = {m["condition_id"] for m in got}
            markets += got + [placeholder(c) for c in batch if c not in found]
    return rows, capped, markets


def _fill_row(wallet: str, r: dict) -> tuple:
    price, size = float(r["price"]), float(r["size"])
    usdc = float(r.get("usdc_size") or price * size)
    return (wallet, r["transaction_hash"], str(r["token_id"]), r["side"].upper(),
            price, size, usdc, int(r["timestamp"]), r["condition_id"])


def insert_game_fills(conn, rows: list[tuple]) -> tuple[int, list[tuple]]:
    """Insert fills on known game markets. Returns (inserted, rows whose market isn't stored yet)."""
    ids = list({r[8] for r in rows})
    status = {r["condition_id"]: r["is_game"] for r in conn.execute(
        "SELECT condition_id, is_game FROM markets WHERE condition_id = ANY(%s)", (ids,))}
    keep = [r for r in rows if status.get(r[8])]
    pending = [r for r in rows if r[8] not in status]
    with conn.cursor() as cur:
        for i in range(0, len(keep), 2000):  # executemany pipelines the inserts: one round trip per chunk
            cur.executemany(INSERT_FILL, keep[i:i + 2000])
    return len(keep), pending


def store_wallet(conn, wallet: str, rows: list[dict], capped: bool, markets: list[dict]) -> tuple[int, list]:
    if markets:
        store_markets(conn, markets)
    kept, pending = insert_game_fills(conn, [_fill_row(wallet, r) for r in rows])
    newest = max((int(r["timestamp"]) for r in rows), default=None)
    conn.execute("""UPDATE sources SET last_synced_ts = GREATEST(last_synced_ts, COALESCE(%s, last_synced_ts)),
                    last_sync_at = now(), sync_capped = %s WHERE wallet = %s""", (newest, capped, wallet))
    conn.commit()
    return kept, pending


def sync_all(conn, client: PolymarketClient, limit: int | None = None, deadline: float | None = None) -> dict:
    floor = int(time.time()) - config.LOOKBACK_DAYS * 86400
    wallets = conn.execute(
        """SELECT wallet, GREATEST(last_synced_ts, %s) AS since FROM sources WHERE active
           ORDER BY last_sync_at NULLS FIRST, wallet LIMIT %s""", (floor, limit or 1_000_000)).fetchall()
    stats = {"wallets": 0, "fills": 0, "capped": 0}
    claims = MarketClaims({r["condition_id"] for r in conn.execute("SELECT condition_id FROM markets")})
    sport_codes(client)
    pending: list[tuple] = []  # fills whose market another worker was still looking up
    # Network in threads; one writer connection on the main thread.
    with ThreadPoolExecutor(max_workers=config.WORKERS) as pool:
        futs = {}
        for w in wallets:
            futs[pool.submit(_guarded_fetch, client, w["wallet"], w["since"], deadline, claims)] = w["wallet"]
        for f in as_completed(futs):
            wallet = futs[f]
            try:
                res = f.result()
            except Exception as e:
                log.warning("sync %s failed: %s", wallet, e)
                continue
            if res is None:
                continue
            rows, capped, markets = res
            kept, pend = store_wallet(conn, wallet, rows, capped, markets)
            stats["fills"] += kept
            pending += pend
            stats["wallets"] += 1
            stats["capped"] += int(capped)
            if stats["wallets"] % 25 == 0:
                log.info("synced %d/%d wallets, %d sports fills", stats["wallets"], len(wallets), stats["fills"])
    if pending:
        kept, _ = insert_game_fills(conn, pending)
        conn.commit()
        stats["fills"] += kept
    return stats


def _guarded_fetch(client, wallet, since, deadline, claims):
    if deadline and time.time() > deadline:
        return None
    return fetch_wallet(client, wallet, since, claims)

