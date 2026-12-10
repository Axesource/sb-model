"""Turn fills into picks, attach closing / lagged prices, and settle them."""
from __future__ import annotations

import bisect
import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import config
from .client import PolymarketClient

log = logging.getLogger(__name__)

BUILD = """
WITH f AS (
    SELECT f.*, extract(epoch FROM m.game_start)::bigint AS gs, m.fee_rate
    FROM fills f JOIN markets m USING (condition_id)
    WHERE m.is_game AND m.game_start IS NOT NULL
), agg AS (
    SELECT wallet, token_id, condition_id,
        min(ts) FILTER (WHERE side = 'BUY' AND ts < gs)                AS first_at,
        max(ts) FILTER (WHERE side = 'BUY' AND ts < gs)                AS last_at,
        coalesce(sum(size) FILTER (WHERE side = 'BUY' AND ts < gs), 0) AS buy_shares,
        coalesce(sum(usdc) FILTER (WHERE side = 'BUY' AND ts < gs), 0) AS buy_usdc,
        coalesce(sum(size) FILTER (WHERE side = 'SELL' AND ts < gs), 0) AS sell_shares,
        coalesce(sum(usdc) FILTER (WHERE side = 'SELL' AND ts < gs), 0) AS sell_usdc,
        count(*) FILTER (WHERE ts < gs)                                AS n_fills,
        count(*) FILTER (WHERE ts >= gs)                               AS inplay_fills,
        coalesce(sum(fee_rate * price * (1 - price) * size) FILTER (WHERE side = 'BUY' AND ts < gs), 0) AS fee_est
    FROM f
    WHERE (%(wallets)s::text[] IS NULL OR wallet = ANY(%(wallets)s::text[]))
    GROUP BY wallet, token_id, condition_id
)
INSERT INTO picks (wallet, token_id, condition_id, first_at, last_at, buy_shares, buy_usdc, sell_shares, sell_usdc,
                   avg_price, n_fills, inplay_fills, fee_est, updated_at)
SELECT wallet, token_id, condition_id, first_at, last_at, buy_shares, buy_usdc, sell_shares, sell_usdc,
       buy_usdc / buy_shares, n_fills, inplay_fills, fee_est, now()
FROM agg WHERE buy_usdc >= %(min_usdc)s AND buy_shares > 0
ON CONFLICT (wallet, token_id) DO UPDATE SET
    first_at = EXCLUDED.first_at, last_at = EXCLUDED.last_at, buy_shares = EXCLUDED.buy_shares,
    buy_usdc = EXCLUDED.buy_usdc, sell_shares = EXCLUDED.sell_shares, sell_usdc = EXCLUDED.sell_usdc,
    avg_price = EXCLUDED.avg_price, n_fills = EXCLUDED.n_fills, inplay_fills = EXCLUDED.inplay_fills,
    fee_est = EXCLUDED.fee_est, updated_at = now(), settled = false,
    -- the lagged price depends on first_at, so recompute it if that moved
    lag_price = CASE WHEN picks.first_at = EXCLUDED.first_at THEN picks.lag_price END,
    lag_clv   = CASE WHEN picks.first_at = EXCLUDED.first_at THEN picks.lag_clv END,
    raw_clv   = CASE WHEN picks.close_price IS NOT NULL
                     THEN (picks.close_price - EXCLUDED.avg_price) * 100 END
WHERE (picks.first_at, picks.buy_shares, picks.sell_shares, picks.n_fills, picks.inplay_fills)
      IS DISTINCT FROM
      (EXCLUDED.first_at, EXCLUDED.buy_shares, EXCLUDED.sell_shares, EXCLUDED.n_fills, EXCLUDED.inplay_fills)
"""

SETTLE = """
UPDATE picks p SET
    payout = m.payouts[t.outcome_index + 1],
    pnl = GREATEST(p.buy_shares - p.sell_shares, 0) * m.payouts[t.outcome_index + 1]
          + p.sell_usdc - p.buy_usdc - p.fee_est,
    settled = true, updated_at = now()
FROM markets m, tokens t
WHERE p.condition_id = m.condition_id AND t.token_id = p.token_id
  AND m.closed AND m.payouts IS NOT NULL AND NOT p.settled
"""


def build_picks(conn, wallets: list[str] | None = None) -> int:
    cur = conn.execute(BUILD, {"wallets": wallets, "min_usdc": config.MIN_PICK_USDC})
    n = cur.rowcount
    conn.commit()
    return n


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


def _bucket(window: int) -> int:
    return 60 if window <= 2 * 86400 else 300


def tokens_needing_prices(conn, limit: int | None = None) -> list[dict]:
    return conn.execute(
        """SELECT p.token_id, extract(epoch FROM m.game_start)::bigint AS gs, min(p.first_at) AS first
           FROM picks p JOIN markets m USING (condition_id)
           LEFT JOIN price_fetches pf ON pf.token_id = p.token_id
           WHERE m.game_start < now()
           GROUP BY p.token_id, m.game_start, pf.window_start, pf.close_price
           -- fetch if never fetched, if a new earlier pick needs an earlier window,
           -- or if picks were added after the fetch (e.g. a newly discovered wallet)
           HAVING pf.window_start IS NULL
               OR pf.window_start > GREATEST(min(p.first_at) - 3600,
                                             extract(epoch FROM m.game_start)::bigint - %s)
               OR (pf.close_price IS NOT NULL AND bool_or(p.lag_price IS NULL OR p.close_price IS NULL)
                   AND bool_or(p.updated_at > pf.fetched_at))
           ORDER BY m.game_start DESC LIMIT %s""",
        (config.PRICE_WINDOW_DAYS * 86400, limit or 10_000_000)).fetchall()


def fetch_prices(conn, client: PolymarketClient, limit: int | None = None, deadline: float | None = None) -> int:
    """Fetch each started game's price history once, and write closing + lagged prices and CLV onto picks."""
    todo = tokens_needing_prices(conn, limit)
    log.info("price histories to fetch: %d", len(todo))
    done = 0

    def work(t):
        if deadline and time.time() > deadline:
            return t, None
        gs = int(t["gs"])
        start = max(int(t["first"]) - 3600, gs - config.PRICE_WINDOW_DAYS * 86400)
        end = gs + 1
        pts = client.price_history(t["token_id"], start, end, _bucket(end - start))
        return t, (start, end, sorted((int(p["timestamp"]), float(p["price"])) for p in pts))

    with ThreadPoolExecutor(max_workers=config.WORKERS) as pool:
        for f in as_completed([pool.submit(work, t) for t in todo]):
            try:
                t, res = f.result()
            except Exception as e:
                log.warning("price history failed: %s", e)
                continue
            if res is None:
                continue
            start, end, pts = res
            gs = int(t["gs"])
            close = price_at(pts, gs - 1)
            with conn.cursor() as cur:
                cur.execute("""INSERT INTO price_fetches (token_id, window_start, window_end, n_points, close_price)
                               VALUES (%s,%s,%s,%s,%s) ON CONFLICT (token_id) DO UPDATE SET
                               window_start = EXCLUDED.window_start, window_end = EXCLUDED.window_end,
                               n_points = EXCLUDED.n_points, close_price = EXCLUDED.close_price,
                               fetched_at = now()""",
                            (t["token_id"], start, end, len(pts), close))
                if close is not None:
                    rows = conn.execute("SELECT wallet, first_at, avg_price FROM picks WHERE token_id = %s",
                                        (t["token_id"],)).fetchall()
                    upd = []
                    for r in rows:
                        lag = price_at(pts, min(int(r["first_at"]) + config.LAG_SECONDS, gs - 1))
                        upd.append((close, lag, (close - float(r["avg_price"])) * 100,
                                    (close - lag) * 100 if lag is not None else None, r["wallet"], t["token_id"]))
                    cur.executemany(
                        """UPDATE picks SET close_price=%s, lag_price=%s, raw_clv=%s, lag_clv=%s, updated_at=now()
                           WHERE wallet=%s AND token_id=%s""", upd)
            conn.commit()
            done += 1
    return done


def prune_fills(conn, keep_days: int | None = None) -> int:
    """Drop raw fills of games older than the lookback. Their picks and scores are kept."""
    keep_days = keep_days or config.LOOKBACK_DAYS + 10
    n = conn.execute(
        """DELETE FROM fills f USING markets m WHERE f.condition_id = m.condition_id
           AND m.game_start < now() - make_interval(days => %s)""", (keep_days,)).rowcount
    conn.commit()
    return n
