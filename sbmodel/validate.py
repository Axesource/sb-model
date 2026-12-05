"""Phase 0 test: our P&L per wallet vs Polymarket's own position P&L on the same settled markets."""
from __future__ import annotations

import logging

from .client import PolymarketClient

log = logging.getLogger(__name__)

OUR_PNL = """
SELECT f.condition_id,
       sum(CASE WHEN f.side = 'BUY' THEN f.size ELSE -f.size END * m.payouts[t.outcome_index + 1])
     + sum(CASE WHEN f.side = 'SELL' THEN f.usdc ELSE -f.usdc END) AS pnl
FROM fills f JOIN markets m USING (condition_id) JOIN tokens t ON t.token_id = f.token_id
WHERE f.wallet = %s AND m.closed AND m.game_start > now() - interval '80 days'
GROUP BY f.condition_id
ORDER BY max(f.ts) DESC
LIMIT %s
"""


def validate(conn, client: PolymarketClient, n_wallets: int = 20, markets_per_wallet: int = 40) -> list[dict]:
    wallets = [r["wallet"] for r in conn.execute(
        """SELECT wallet FROM scores WHERE day = (SELECT max(day) FROM scores) AND NOT ('high_frequency' = ANY(flags))
           ORDER BY n_settled DESC LIMIT %s""", (n_wallets,))]
    out = []
    for w in wallets:
        ours = {r["condition_id"]: float(r["pnl"]) for r in conn.execute(OUR_PNL, (w, markets_per_wallet))}
        if not ours:
            continue
        ids = list(ours)
        theirs: dict[str, float] = {}
        for i in range(0, len(ids), 20):
            for status in ("CLOSED", "REDEEMABLE", "REDEEMABLE_LOST"):
                try:
                    for p in client.positions(w, ids[i:i + 20], status):
                        theirs[p["condition_id"]] = theirs.get(p["condition_id"], 0.0) + float(p.get("total_pnl") or 0)
                except Exception as e:
                    log.warning("positions %s %s: %s", w, status, e)
        common = [c for c in ids if c in theirs]
        a = sum(ours[c] for c in common)
        b = sum(theirs[c] for c in common)
        gross = sum(abs(ours[c]) for c in common) or 1.0
        diff = abs(a - b) / max(abs(b), gross * 0.1)
        out.append({"wallet": w, "markets": len(common), "ours": round(a, 2), "polymarket": round(b, 2),
                    "diff_pct": round(100 * diff, 2), "pass": diff <= 0.02})
    return out
