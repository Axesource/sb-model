"""Dump what the walk-forward backtest needs, read-only, to OUT/*.csv.gz (uploaded as a workflow artifact)."""
from __future__ import annotations

from .common import connect_readonly, copy_out, emit

QUERIES = {
    "picks": """
        SELECT p.wallet_id, p.token, p.first_at, p.last_at, p.buy_shares, p.buy_usdc, p.sell_shares, p.sell_usdc,
               p.avg_price, p.n_fills, p.inplay_fills, p.live_buy_shares, p.live_buy_usdc, p.live_sell_shares,
               p.live_sell_usdc, p.fee_est, p.lag_price, p.close_price, p.raw_clv, p.lag_clv, p.payout, p.pnl,
               p.settled
        FROM picks p""",
    "tokens": """SELECT id, condition_id, outcome_index, outcome FROM tokens""",
    "markets": """
        SELECT condition_id, left(question, 100) AS question, event_slug, left(event_title, 100) AS event_title, sport,
               market_type, line, extract(epoch FROM game_start)::bigint AS gs, is_game, neg_risk, fee_rate, closed,
               payouts::text AS payouts, outcomes::text AS outcomes
        FROM markets""",
    "sources": """
        SELECT id, wallet, name, discovered_via::text AS discovered_via, extract(epoch FROM first_seen)::bigint AS first_seen,
               last_synced_ts, sync_capped, heavy, active, lb_pnl, lb_vol
        FROM sources""",
    "removed": """
        SELECT wallet, reason, lb_pnl, n_settled, pnl, roi, lag_clv, extract(epoch FROM removed_at)::bigint AS removed_at
        FROM removed_wallets""",
    "scores": """SELECT * FROM scores WHERE day = (SELECT max(day) FROM scores)""",
    "price_fetches": """SELECT token, window_start, window_end, n_points, close_price FROM price_fetches""",
}


def main():
    conn = connect_readonly()
    for name, sql in QUERIES.items():
        size = copy_out(conn, sql, name)
        emit("EXTRACT", {"name": name, "bytes": size})


if __name__ == "__main__":
    main()
