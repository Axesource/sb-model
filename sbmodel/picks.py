"""Turn fills into picks, attach closing / lagged prices, and settle them."""
from __future__ import annotations

import bisect
import logging
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from . import config
from .client import PolymarketClient

log = logging.getLogger(__name__)

SETTLE = """
UPDATE picks p SET
    payout = m.payouts[t.outcome_index + 1],
    pnl = CASE WHEN p.buy_shares > 0 THEN
              GREATEST(p.buy_shares - p.sell_shares, 0) * m.payouts[t.outcome_index + 1]
              + p.sell_usdc - p.buy_usdc - p.fee_est END,
    settled = true
FROM tokens t, markets m
WHERE t.id = p.token AND m.condition_id = t.condition_id
  AND m.closed AND m.payouts IS NOT NULL AND NOT p.settled
"""


def settle_picks(conn) -> int:
    n = conn.execute(SETTLE).rowcount
    conn.commit()
    return n


# ---- prices --------------------------------------------------------------

def price_at(points: list[tuple[int, float]], t: int) -> float | None:
    """Last observed price at or before t (points sorted by ts)."""
    if not points:
        return None
    i = bisect.bisect_right([p[0] for p in points], t) - 1
    if i >= 0:
        return points[i][1]
    # Nothing before t: accept the first point if it is within 15 minutes.
    return points[0][1] if points[0][0] - t <= 900 else None


# Polymarket keeps 1-minute prices for about 7 days and 5-minute prices for about 60 days, then only 30-minute
# ones; asking for a finer bucket than it still keeps returns no points at all.
KEEP_1M_SECONDS = int(6.5 * 86400)
KEEP_5M_SECONDS = 59 * 86400


def _bucket(window: int, start: int, now: int | None = None) -> int:
    """The finest bucket Polymarket still serves for a window starting at start (and 5 minutes past 2 days long)."""
    age = (now if now is not None else int(time.time())) - start
    by_age = 60 if age < KEEP_1M_SECONDS else 300 if age < KEEP_5M_SECONDS else 1800
    return max(by_age, 60 if window <= 2 * 86400 else 300)


# Polymarket stamps the last bucket of the window asked for, and a point it adds just before the window's end, with the
# latest price at the time of the request, not the price then: read after the game, a window that ended at the start
# showed the result there (Dec 15: 29% of 30-minute reads closed at exactly 0 or 1, about 2% of the finer ones), and
# read during it, the price in play. The points are otherwise the price as of their time (a fresh read across the
# start shows the pre-game price on every point before it). So a read runs one bucket past the start, never past
# now, and keeps only the buckets that ended before the window's end: the close is the last point before the start.
READING = 2   # price_fetches.reading of a fetch read this way (NULL: before Dec 15)


def complete(points, end: int, bucket: int) -> list[tuple[int, float]]:
    """(ts, price) of the buckets that ended before the window's end, sorted by time."""
    return sorted((int(p["timestamp"]), float(p["price"])) for p in points if int(p["timestamp"]) + bucket < end)


def read_history(client: PolymarketClient, token_id: str, start: int, gs: int,
                 now: int | None = None) -> tuple[int, int, list[tuple[int, float]]]:
    """A side's prices from start to just past the game's start gs, as (window end, bucket, points), with only whole
    buckets kept (see READING): the point before gs is the price at most one bucket before it."""
    bucket = _bucket(gs + 300 - start, start, now)
    end = min(gs + bucket, (now if now is not None else int(time.time())) - 1)
    return end, bucket, complete(client.price_history(token_id, start, end, bucket), end, bucket)


def tokens_needing_prices(conn, limit: int | None = None, wallet_ids: list[int] | None = None) -> list[dict]:
    """Started games whose price history is missing or stale. With wallet_ids, only games those wallets bet
    (a hand review); the window and checks still count every wallet's picks on the game, so the CLV written
    for the others stays the same as a full run would write."""
    return conn.execute(
        """SELECT p.token, t.token_id, extract(epoch FROM m.game_start)::bigint AS gs, min(p.first_at) AS first
           FROM picks p JOIN tokens t ON t.id = p.token JOIN markets m ON m.condition_id = t.condition_id
           LEFT JOIN price_fetches pf ON pf.token = p.token
           WHERE m.game_start < now() AND p.buy_usdc >= %s AND m.market_type = ANY(%s)
             AND (%s::int[] IS NULL OR p.token IN (SELECT q.token FROM picks q WHERE q.wallet_id = ANY(%s::int[])))
           GROUP BY p.token, t.token_id, t.outcome_index, m.game_start, m.payouts, pf.window_start, pf.close_price,
                    pf.n_points, pf.bucket, pf.reading, pf.fetched_at
           -- fetch if never fetched, if a new earlier pick needs an earlier window,
           -- if picks were added after the fetch (e.g. a newly discovered wallet),
           -- if it came back empty with a finer bucket than Polymarket keeps for that window by now,
           -- or if it was read before Dec 15's fix (see READING) and its close may be the latest price: no bucket
           -- recorded, a start off the bucket grid (the window's last bucket began before it), a close at the
           -- result or near it, or read within 8 hours of the start (the price in play)
           HAVING pf.window_start IS NULL
               OR (pf.reading IS NULL AND (
                      pf.bucket IS NULL
                   OR extract(epoch FROM m.game_start)::bigint %% nullif(pf.bucket, 0) <> 0
                   OR pf.close_price <= 0.01 OR pf.close_price >= 0.99
                   OR abs(pf.close_price - m.payouts[t.outcome_index + 1]) <= 0.05
                   OR pf.fetched_at < m.game_start + interval '8 hours'))
               OR pf.window_start > GREATEST(min(p.first_at) - 3600,
                                             extract(epoch FROM m.game_start)::bigint - %s)
               OR (pf.close_price IS NOT NULL AND bool_or(p.lag_price IS NULL OR p.close_price IS NULL)
                   AND bool_or(p.updated_at > pf.fetched_at))
               OR (pf.n_points = 0 AND coalesce(pf.bucket, 0) <
                   CASE WHEN pf.window_start > extract(epoch FROM now()) - %s THEN 60
                        WHEN pf.window_start > extract(epoch FROM now()) - %s THEN 300 ELSE 1800 END)
           ORDER BY m.game_start DESC LIMIT %s""",
        (config.MIN_PICK_USDC, list(config.MAIN_LINES), wallet_ids, wallet_ids, config.PRICE_WINDOW_DAYS * 86400,
         KEEP_1M_SECONDS, KEEP_5M_SECONDS, limit or 10_000_000)).fetchall()


UPSERT_FETCH = """
INSERT INTO price_fetches (token, window_start, window_end, n_points, close_price, bucket, reading)
VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (token) DO UPDATE SET
    window_start = EXCLUDED.window_start, window_end = EXCLUDED.window_end,
    n_points = EXCLUDED.n_points, close_price = EXCLUDED.close_price, bucket = EXCLUDED.bucket,
    reading = EXCLUDED.reading, fetched_at = now()
"""

UPDATE_CLV = """
UPDATE picks SET close_price=%s, lag_price=%s, raw_clv=%s, lag_clv=%s, updated_at=now()
WHERE wallet_id=%s AND token=%s
"""


def write_prices(conn, results: list[tuple]) -> None:
    """Write a batch of fetched histories: closing price per token, lagged price and CLV per pick.
    One round trip per statement type per batch; the database link, not Polymarket, was the bottleneck."""
    closes = {}
    fetch_rows = []
    for t, (start, end, pts, *rest) in results:
        close = price_at(pts, int(t["gs"]) - 1)
        closes[t["token"]] = (close, pts, int(t["gs"]))
        fetch_rows.append((t["token"], start, end, len(pts), close, rest[0] if rest else None, READING))
    with conn.cursor() as cur:
        cur.executemany(UPSERT_FETCH, fetch_rows)
        priced = [tok for tok, (close, _, _) in closes.items() if close is not None]
        upd = []
        if priced:
            for r in conn.execute("""SELECT wallet_id, token, first_at, avg_price FROM picks
                                     WHERE token = ANY(%s) AND first_at IS NOT NULL""", (priced,)):
                close, pts, gs = closes[r["token"]]
                lag = price_at(pts, min(int(r["first_at"]) + config.LAG_SECONDS, gs - 1))
                upd.append((close, lag, (close - float(r["avg_price"])) * 100,
                            (close - lag) * 100 if lag is not None else None, r["wallet_id"], r["token"]))
        for i in range(0, len(upd), 5000):
            cur.executemany(UPDATE_CLV, upd[i:i + 5000])
    conn.commit()


def fetch_prices(conn, client: PolymarketClient, limit: int | None = None, deadline: float | None = None,
                 wallet_ids: list[int] | None = None) -> int:
    """Fetch each started game's price history once, and write closing + lagged prices and CLV onto picks.
    Stops at the deadline; whatever is left is picked up by the next run. wallet_ids: only those wallets' games."""
    todo = tokens_needing_prices(conn, limit, wallet_ids)
    log.info("price histories to fetch: %d", len(todo))
    done = 0
    batch: list[tuple] = []

    def work(t):
        gs = int(t["gs"])
        start = max(int(t["first"]) - 3600, gs - config.PRICE_WINDOW_DAYS * 86400)
        end, bucket, pts = read_history(client, t["token_id"], start, gs)
        return t, (start, end, pts, bucket)

    queue = list(todo)
    with ThreadPoolExecutor(max_workers=config.WORKERS) as pool:
        futs = set()

        def refill():
            while queue and len(futs) < config.WORKERS * 4 and not (deadline and time.time() > deadline):
                futs.add(pool.submit(work, queue.pop(0)))

        refill()
        while futs:
            finished, _ = wait(futs, return_when=FIRST_COMPLETED)
            for f in finished:
                futs.discard(f)
                try:
                    batch.append(f.result())
                except Exception as e:
                    log.warning("price history failed: %s", e)
            if len(batch) >= 250 or (not futs and batch):
                write_prices(conn, batch)
                done += len(batch)
                batch = []
                if done % 10000 < 250:
                    log.info("price histories written: %d/%d", done, len(todo))
            refill()
    if batch:
        write_prices(conn, batch)
        done += len(batch)
    return done
