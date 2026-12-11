"""Take bots, hedgers and wallets that add nothing out of the database.

Removed: wallets dropped at download as bots (too many trades even on games alone), wallets the scoring leaves
out as bots or hedgers (arbitrage, market making on both sides, flipping, wash trading, high frequency), and,
off the profit leaderboards, wallets with under 10 bets in 90 days or with no bets that count at all. A wallet on
a profit leaderboard stays even when it's quiet, so it's tracked again as soon as it bets.

A removed wallet's picks, scores and source row are deleted, then the markets nobody holds a pick in any more;
all of it goes to the archive first (sbmodel/archive.py).
The wallet goes on removed_wallets with its reason and its last record (bets settled, P&L, ROI, lagged CLV).
Discovery never adds a bot or hedger back; a wallet removed for too little activity can come back after
QUIET_BLOCK_DAYS, if it shows up again on a leaderboard or in a big game. Everything about a wallet can be read
again from Polymarket: delete its removed_wallets row and run discover and sync.
"""
from __future__ import annotations

import logging

from . import archive, prune
from .scoring import EXCLUDE_FLAGS

log = logging.getLogger(__name__)

PROFIT_BOARDS = ["lb:all:pnl", "lb:month:pnl", "lb:week:pnl", "lb:month:volume"]
LOW_ACTIVITY_BETS = 10  # bets with a closing price in 90 days; 50 are needed to be ranked
QUIET_BLOCK_DAYS = 30   # how long discovery leaves out a wallet removed for too little activity

PLAN = """
CREATE TEMP TABLE cleanup ON COMMIT DROP AS
WITH latest AS (SELECT wallet, role, n_clv, flags, n_settled, pnl, roi, lag_clv
                FROM scores WHERE day = (SELECT max(day) FROM scores)),
w AS (
    SELECT s.wallet, s.id, s.name, s.lb_pnl, s.active, s.last_synced_ts, l.role, l.n_clv, l.flags,
           l.n_settled, l.pnl, l.roi, l.lag_clv, s.discovered_via && %(boards)s::text[] AS on_board
    FROM sources s LEFT JOIN latest l ON l.wallet = s.wallet
)
SELECT wallet, id, name, lb_pnl, n_settled, pnl, roi, lag_clv,
       CASE WHEN NOT active THEN 'bot: too many trades even on games'
            WHEN role = 'excluded' THEN 'bot or hedger: ' || array_to_string(
                ARRAY(SELECT f FROM unnest(flags) f WHERE f = ANY(%(exclude)s::text[]) ORDER BY f), ', ')
            WHEN on_board THEN NULL
            WHEN role = 'thin' AND n_clv < %(low)s THEN 'low activity: under 10 bets in 90 days'
            WHEN role IS NULL AND last_synced_ts > 0
                 AND NOT EXISTS (SELECT 1 FROM picks p WHERE p.wallet_id = w.id) THEN 'no bets that count'
       END AS reason
FROM w
"""


def remove_wallets(conn, compact: bool = True) -> dict:
    """Returns how many wallets were removed for each reason, how many are left, and the database size."""
    params = {"boards": PROFIT_BOARDS, "exclude": sorted(EXCLUDE_FLAGS), "low": LOW_ACTIVITY_BETS}
    before = conn.execute("SELECT count(*) AS n FROM sources").fetchone()["n"]
    with conn.cursor() as cur:
        cur.execute(PLAN, params)
        cur.execute("DELETE FROM cleanup WHERE reason IS NULL")
        cur.execute("""SELECT split_part(reason, ':', 1) AS why, count(*) AS n FROM cleanup GROUP BY 1""")
        by_reason = {r["why"]: r["n"] for r in cur.fetchall()}
    try:  # the rows go to the archive before anything is deleted; if they can't, nothing is
        archived = archive.keep(conn, "cleanup", {
            "picks": f"{archive.PICKS} JOIN cleanup c ON c.id = p.wallet_id",
            "sources": f"{archive.SOURCES} JOIN cleanup c ON c.id = s.id",
            "scores": f"{archive.SCORES} JOIN cleanup c ON c.wallet = sc.wallet"
                      " WHERE sc.day = (SELECT max(day) FROM scores)",
        })
    except Exception:
        conn.rollback()
        raise
    with conn.cursor() as cur:
        cur.execute("""INSERT INTO removed_wallets (wallet, name, reason, lb_pnl, n_settled, pnl, roi, lag_clv)
                       SELECT wallet, name, reason, lb_pnl, n_settled, pnl, roi, lag_clv FROM cleanup
                       ON CONFLICT (wallet) DO UPDATE SET reason = EXCLUDED.reason, removed_at = now(),
                           n_settled = EXCLUDED.n_settled, pnl = EXCLUDED.pnl, roi = EXCLUDED.roi,
                           lag_clv = EXCLUDED.lag_clv""")
        cur.execute("DELETE FROM picks p USING cleanup c WHERE p.wallet_id = c.id")
        picks = cur.rowcount
        cur.execute("DELETE FROM scores sc USING cleanup c WHERE sc.wallet = c.wallet")
        cur.execute("DELETE FROM sources s USING cleanup c WHERE s.wallet = c.wallet")
        removed = cur.rowcount
    conn.commit()
    out = {"before": before, "removed": removed, "by_reason": by_reason, "picks_deleted": picks, "archived": archived,
           "left": conn.execute("SELECT count(*) AS n FROM sources").fetchone()["n"]}
    out["pruned"] = prune.prune(conn)  # markets, tokens and price histories nobody holds a pick in any more
    out["database_mb"] = round(prune.compact(conn) if compact else prune.vacuum(conn), 1)
    log.info("cleanup: %s", out)
    return out
