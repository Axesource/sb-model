"""Every real bid and ask the live system has logged, with the close and whether a buy at the bid filled, read-only, to
OUT/quotes.csv.gz. Used to check a replay's prices (worked out from trades) against the exchange's own book.
No wallets, stakes or results in money."""
from __future__ import annotations

from .common import connect_readonly, copy_out, emit

SQL = """
    SELECT 'fast' AS src, token_id, extract(epoch FROM detected_at)::bigint AS t, extract(epoch FROM game_start)::bigint AS gs,
           bid, ask, close_price AS close, maker_filled::int AS filled, payout, round(rating::numeric, 3) AS rating, NULL AS verdict
    FROM fast_signals WHERE book_src = 'clob'
    UNION ALL
    SELECT 'shadow', token_id, extract(epoch FROM run_at)::bigint, extract(epoch FROM game_start)::bigint,
           bid, ask, close_price, bid_filled::int, payout, NULL, eligible::text
    FROM card_shadow
    UNION ALL
    SELECT 'paper', token_id, extract(epoch FROM logged_at)::bigint, extract(epoch FROM game_start)::bigint,
           bid, price, close_price, filled::int, payout, NULL, rule::text
    FROM paper_picks
    UNION ALL
    SELECT 'rule', token_id, extract(epoch FROM decided_at)::bigint, extract(epoch FROM game_start)::bigint,
           my_price, best_ask, close_price, filled::int, payout, NULL, verdict
    FROM rule_picks
"""


def main():
    emit("QUOTES", {"bytes": copy_out(connect_readonly(), SQL, "quotes")})


if __name__ == "__main__":
    main()
