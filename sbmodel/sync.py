"""Pull each wallet's trades (incrementally) and add the ones on sports games to its per-token totals."""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from . import config
from .catalogue import parse_market, placeholder, sport_codes, store_markets
from .client import PolymarketClient

log = logging.getLogger(__name__)

# Additive upsert: each sync adds the new fills' totals to the wallet's row for that token.
UPSERT_PICK = """
INSERT INTO picks AS p (wallet, token_id, first_at, last_at, buy_shares, buy_usdc, sell_shares, sell_usdc, avg_price,
                        n_fills, inplay_fills, live_buy_shares, live_buy_usdc, live_sell_shares, live_sell_usdc,
                        fee_est, updated_at)
VALUES (%(wallet)s, %(token_id)s, %(first_at)s, %(last_at)s, %(buy_shares)s, %(buy_usdc)s, %(sell_shares)s,
        %(sell_usdc)s, %(buy_usdc)s / NULLIF(%(buy_shares)s, 0), %(n_fills)s, %(inplay_fills)s,
        %(live_buy_shares)s, %(live_buy_usdc)s, %(live_sell_shares)s, %(live_sell_usdc)s, %(fee_est)s, now())
ON CONFLICT (wallet, token_id) DO UPDATE SET
    first_at = LEAST(p.first_at, EXCLUDED.first_at),
    last_at = GREATEST(p.last_at, EXCLUDED.last_at),
    buy_shares = p.buy_shares + EXCLUDED.buy_shares,
    buy_usdc = p.buy_usdc + EXCLUDED.buy_usdc,
    sell_shares = p.sell_shares + EXCLUDED.sell_shares,
    sell_usdc = p.sell_usdc + EXCLUDED.sell_usdc,
    avg_price = (p.buy_usdc + EXCLUDED.buy_usdc) / NULLIF(p.buy_shares + EXCLUDED.buy_shares, 0),
    n_fills = p.n_fills + EXCLUDED.n_fills,
    inplay_fills = p.inplay_fills + EXCLUDED.inplay_fills,
    live_buy_shares = p.live_buy_shares + EXCLUDED.live_buy_shares,
    live_buy_usdc = p.live_buy_usdc + EXCLUDED.live_buy_usdc,
    live_sell_shares = p.live_sell_shares + EXCLUDED.live_sell_shares,
    live_sell_usdc = p.live_sell_usdc + EXCLUDED.live_sell_usdc,
    fee_est = p.fee_est + EXCLUDED.fee_est,
    settled = false,
    updated_at = CASE WHEN EXCLUDED.n_fills > 0 THEN now() ELSE p.updated_at END,
    lag_price = CASE WHEN EXCLUDED.first_at < p.first_at THEN NULL ELSE p.lag_price END,
    lag_clv = CASE WHEN EXCLUDED.first_at < p.first_at THEN NULL ELSE p.lag_clv END,
    raw_clv = CASE WHEN p.close_price IS NOT NULL
                   THEN (p.close_price - (p.buy_usdc + EXCLUDED.buy_usdc)
                         / NULLIF(p.buy_shares + EXCLUDED.buy_shares, 0)) * 100 END
"""


def aggregate(wallet: str, rows: list[dict], markets: dict[str, dict]) -> list[dict]:
    """Sum fills per token, split at the game's start time. markets: condition_id -> {game_start_ts, fee_rate}."""
    out: dict[str, dict] = {}
    for r in rows:
        m = markets[r["condition_id"]]
        tok = str(r["token_id"])
        a = out.get(tok)
        if a is None:
            a = out[tok] = {"wallet": wallet, "token_id": tok, "first_at": None, "last_at": None,
                            "buy_shares": 0.0, "buy_usdc": 0.0, "sell_shares": 0.0, "sell_usdc": 0.0,
                            "n_fills": 0, "inplay_fills": 0, "live_buy_shares": 0.0, "live_buy_usdc": 0.0,
                            "live_sell_shares": 0.0, "live_sell_usdc": 0.0, "fee_est": 0.0}
        price, size, ts = float(r["price"]), float(r["size"]), int(r["timestamp"])
        usdc = float(r.get("usdc_size") or price * size)
        buy = r["side"].upper() == "BUY"
        if ts < m["gs"]:
            a["n_fills"] += 1
            if buy:
                a["buy_shares"] += size
                a["buy_usdc"] += usdc
                a["fee_est"] += m["fee_rate"] * price * (1 - price) * size
                a["first_at"] = ts if a["first_at"] is None else min(a["first_at"], ts)
                a["last_at"] = ts if a["last_at"] is None else max(a["last_at"], ts)
            else:
                a["sell_shares"] += size
                a["sell_usdc"] += usdc
        else:
            a["inplay_fills"] += 1
            if buy:
                a["live_buy_shares"] += size
                a["live_buy_usdc"] += usdc
            else:
                a["live_sell_shares"] += size
                a["live_sell_usdc"] += usdc
    return list(out.values())


def game_markets(conn, condition_ids) -> tuple[dict, set]:
    """(game markets by id with start ts and fee rate, ids known but not games)."""
    games, other = {}, set()
    for r in conn.execute(
            """SELECT condition_id, is_game, extract(epoch FROM game_start)::bigint AS gs, fee_rate
               FROM markets WHERE condition_id = ANY(%s)""", (list(condition_ids),)):
        if r["is_game"] and r["gs"] is not None:
            games[r["condition_id"]] = {"gs": int(r["gs"]), "fee_rate": float(r["fee_rate"])}
        else:
            other.add(r["condition_id"])
    return games, other


ADD_LIVE = """
UPDATE picks SET live_buy_shares = live_buy_shares + %(live_buy_shares)s,
                 live_buy_usdc = live_buy_usdc + %(live_buy_usdc)s,
                 live_sell_shares = live_sell_shares + %(live_sell_shares)s,
                 live_sell_usdc = live_sell_usdc + %(live_sell_usdc)s,
                 inplay_fills = inplay_fills + %(inplay_fills)s
WHERE wallet = %(wallet)s AND token_id = %(token_id)s
"""


def upsert_picks(conn, aggs: list[dict]) -> None:
    """Tokens with pre-game fills get a row. In-play-only activity is added to an existing row but never
    creates one: those bets can't be copied, and storing them would roughly double the table."""
    pre = [a for a in aggs if a["n_fills"] > 0]
    live = [a for a in aggs if a["n_fills"] == 0]
    with conn.cursor() as cur:
        for i in range(0, len(pre), 2000):
            cur.executemany(UPSERT_PICK, pre[i:i + 2000])
        for i in range(0, len(live), 2000):
            cur.executemany(ADD_LIVE, live[i:i + 2000])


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


def store_wallet(conn, wallet: str, rows: list[dict], capped: bool, markets: list[dict]) -> tuple[int, list]:
    """Store one wallet's new fills as totals. Returns (fills used, fills whose market isn't stored yet)."""
    if markets:
        store_markets(conn, markets)
    games, other = game_markets(conn, {r["condition_id"] for r in rows})
    use = [r for r in rows if r["condition_id"] in games]
    pending = [r for r in rows if r["condition_id"] not in games and r["condition_id"] not in other]
    upsert_picks(conn, aggregate(wallet, use, games))
    newest = max((int(r["timestamp"]) for r in rows), default=None)
    conn.execute("""UPDATE sources SET last_synced_ts = GREATEST(last_synced_ts, COALESCE(%s, last_synced_ts)),
                    last_sync_at = now(), sync_capped = %s WHERE wallet = %s""", (newest, capped, wallet))
    conn.commit()  # totals and the sync marker commit together, so a crash can't double-count
    return len(use), [(wallet, r) for r in pending]


def sync_all(conn, client: PolymarketClient, limit: int | None = None, deadline: float | None = None) -> dict:
    floor = int(time.time()) - config.LOOKBACK_DAYS * 86400
    wallets = conn.execute(
        """SELECT wallet, GREATEST(last_synced_ts, %s) AS since FROM sources WHERE active
           ORDER BY last_sync_at NULLS FIRST, wallet LIMIT %s""", (floor, limit or 1_000_000)).fetchall()
    stats = {"wallets": 0, "fills": 0, "capped": 0}
    claims = MarketClaims({r["condition_id"] for r in conn.execute("SELECT condition_id FROM markets")})
    sport_codes(client)
    pending: list[tuple] = []  # fills whose market another worker was still looking up
    # Network in threads; one writer connection on the main thread. Keep only a few wallets in flight:
    # finished downloads wait in memory until the writer stores them, and the writer is the slower side.
    queue = list(wallets)
    with ThreadPoolExecutor(max_workers=config.WORKERS) as pool:
        futs = {}

        def refill():
            while queue and len(futs) < config.WORKERS * 2:
                w = queue.pop(0)
                futs[pool.submit(_guarded_fetch, client, w["wallet"], w["since"], deadline, claims)] = w["wallet"]

        refill()
        while futs:
            done, _ = wait(futs, return_when=FIRST_COMPLETED)
            for f in done:
                wallet = futs.pop(f)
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
            refill()
    if pending:
        games, _ = game_markets(conn, {r["condition_id"] for _, r in pending})
        by_wallet: dict[str, list] = {}
        for w, r in pending:
            if r["condition_id"] in games:
                by_wallet.setdefault(w, []).append(r)
        for w, rs in by_wallet.items():
            upsert_picks(conn, aggregate(w, rs, games))
            stats["fills"] += len(rs)
        conn.commit()
    return stats


def _guarded_fetch(client, wallet, since, deadline, claims):
    if deadline and time.time() > deadline:
        return None
    return fetch_wallet(client, wallet, since, claims)

