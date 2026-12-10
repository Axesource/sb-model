"""Debug one wallet: our stored rows next to Polymarket's own activity and positions for the same markets."""
from __future__ import annotations

import json

from .client import PolymarketClient


def _p(tag, obj):
    print(tag + " " + json.dumps(obj, default=str))


def inspect(conn, client: PolymarketClient, wallet: str, n: int = 12) -> None:
    wallet = wallet.lower()
    rows = conn.execute(
        """SELECT t.token_id, t.condition_id, t.outcome_index, t.outcome, m.question, m.sport, m.market_type,
                  m.game_start, m.payouts, p.first_at, p.last_at,
                  extract(epoch FROM m.game_start)::bigint - p.first_at AS secs_before_start,
                  p.buy_shares, p.buy_usdc, p.sell_shares, p.sell_usdc, p.avg_price, p.n_fills, p.inplay_fills,
                  p.live_buy_shares, p.live_buy_usdc, p.live_sell_shares, p.live_sell_usdc,
                  p.lag_price, p.close_price, p.raw_clv, p.lag_clv, p.payout, p.pnl
           FROM picks p JOIN sources s ON s.id = p.wallet_id JOIN tokens t ON t.id = p.token
           JOIN markets m ON m.condition_id = t.condition_id
           WHERE s.wallet = %s AND m.closed ORDER BY m.game_start DESC LIMIT %s""", (wallet, n)).fetchall()
    for r in rows:
        _p("OURS", dict(r))
    conds = sorted({r["condition_id"] for r in rows})
    for i in range(0, len(conds), 20):
        for a in client.paged("/v2/activity", user=wallet, condition=",".join(conds[i:i + 20]), limit=1000,
                              sort_by="TIMESTAMP", sort_direction="ASC", start=1):
            _p("ACT", {k: a.get(k) for k in ("type", "side", "condition_id", "token_id", "outcome", "price",
                                               "size", "usdc_size", "timestamp", "transaction_hash")})
        for status in ("OPEN", "CLOSED", "REDEEMABLE", "REDEEMABLE_LOST", "MERGEABLE"):
            try:
                for p in client.positions(wallet, conds[i:i + 20], status):
                    _p("POS", {k: p.get(k) for k in (
                        "status", "condition_id", "token_id", "outcome", "avg_price", "total_size", "current_size",
                        "total_cost_usdc", "entry_cost_usdc", "realized_pnl", "unrealized_pnl", "total_pnl",
                        "first_entry_at", "last_event_at")})
            except Exception as e:
                _p("POSERR", {"status": status, "error": str(e)[:200]})
