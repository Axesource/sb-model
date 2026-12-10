"""Phase 0 test: our P&L per wallet vs Polymarket's own position P&L on the same settled outcome tokens."""
from __future__ import annotations

import logging

from .client import PolymarketClient

log = logging.getLogger(__name__)

OUR_PNL = """
SELECT t.token_id, t.condition_id,
       (p.buy_shares + p.live_buy_shares - p.sell_shares - p.live_sell_shares) * m.payouts[t.outcome_index + 1]
       + p.sell_usdc + p.live_sell_usdc - p.buy_usdc - p.live_buy_usdc AS pnl
FROM picks p JOIN sources s ON s.id = p.wallet_id JOIN tokens t ON t.id = p.token
JOIN markets m ON m.condition_id = t.condition_id
WHERE s.wallet = %s AND m.closed AND m.game_start > now() - interval '80 days'
ORDER BY m.game_start DESC
LIMIT %s
"""


def validate(conn, client: PolymarketClient, n_wallets: int = 20, tokens_per_wallet: int = 40) -> list[dict]:
    wallets = [r["wallet"] for r in conn.execute(
        """SELECT wallet FROM scores WHERE day = (SELECT max(day) FROM scores) AND NOT ('high_frequency' = ANY(flags))
           ORDER BY n_settled DESC LIMIT %s""", (n_wallets,))]
    out = []
    for w in wallets:
        rows = conn.execute(OUR_PNL, (w, tokens_per_wallet)).fetchall()
        ours = {r["token_id"]: float(r["pnl"]) for r in rows}
        if not ours:
            continue
        conds = sorted({r["condition_id"] for r in rows})
        theirs: dict[str, float] = {}
        for i in range(0, len(conds), 20):
            # An unredeemed position is listed under several statuses: count each token once.
            for status in ("CLOSED", "REDEEMABLE", "REDEEMABLE_LOST"):
                try:
                    for p in client.positions(w, conds[i:i + 20], status):
                        tok = str(p.get("token_id"))
                        if tok in ours and tok not in theirs:
                            theirs[tok] = float(p.get("total_pnl") or 0)
                except Exception as e:
                    log.warning("positions %s %s: %s", w, status, e)
        common = [t for t in ours if t in theirs]
        a = sum(ours[t] for t in common)
        b = sum(theirs[t] for t in common)
        gross = sum(abs(ours[t]) for t in common) or 1.0
        diff = abs(a - b) / max(abs(b), gross * 0.1)
        out.append({"wallet": w, "tokens": len(common), "ours": round(a, 2), "polymarket": round(b, 2),
                    "diff_pct": round(100 * diff, 2), "pass": diff <= 0.02})
    return out
