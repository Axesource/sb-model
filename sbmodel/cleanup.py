"""Take bots, hedgers and wallets that add nothing out of the database.

Removed: wallets dropped at download as bots (too many trades even on games alone), wallets the scoring leaves
out as bots or hedgers (arbitrage, market making on both sides, flipping, wash trading, high frequency), settled
neutral wallets, and, off the profit leaderboards, wallets with under 10 bets in 90 days or with no bets that count
at all. A wallet on a profit leaderboard stays even when it's quiet, so it's tracked again as soon as it bets.

Settled neutral (Dec 14): 150 or more bets with a closing price in 90 days and lagged CLV within one standard error
of zero, so it is far from being a tail (1.96 above) or a fade (1.96 below), and only the model's tails move the card
(holds and fades add confidence). Our proven winners ($500k+ lifetime sports profit, whose money the paper log reports) stay
whatever their record. Over a month, about one such wallet in 50 would cross into a role; it can come back through
discovery after NEUTRAL_BLOCK_DAYS. This makes room for new wallets on the free plan's 500 MB.

Weak neutral (Dec 26), only when asked for (`cleanup --weak`): lagged CLV below zero over WEAK_BETS or more bets, without
being a fade, so the wallet never starts a bet either. Of 456 such wallets on Dec 21, one was a tail a week later. Hasan had
them removed once, to make room for the wallets waiting to be read, and not every day, so the nightly leaves them. `--weak`
takes no other wallets, and spares our proven winners and the holds.

A list Hasan has looked at and confirmed (Jan 2): `cleanup --wallet 0x... --wallet 0x...` removes those wallets and no
others, whatever their record, except any that is a tail, hold or fade by now (named_wallets).

Old helper rows, only when asked for too (`cleanup --extras`): neutral wallets' daily scores from before today and the
minute watcher's old trades, which no bet, score or page reads (clear_extras).

A removed wallet's picks, scores and source row are deleted, then the markets nobody holds a pick in any more;
all of it goes to the archive first (sbmodel/archive.py).
The wallet goes on removed_wallets with its reason and its last record (bets settled, P&L, ROI, lagged CLV).
Discovery never adds a bot or hedger back; a wallet removed for too little activity can come back after
QUIET_BLOCK_DAYS, if it shows up again on a leaderboard or in a big game. Everything about a wallet can be read
again from Polymarket: delete its removed_wallets row and run discover and sync, or send it for review.
Wallets sent by hand for review (discovered_via 'manual') are kept whatever their record, unless they are bots.
Research tape candidates reviewed with --via tape (discovered_via 'tape') get no such pass: they go like any other.
Quiet tape candidates put on hold (--via hold, discovered_via 'hold'; Hasan, Dec 20) stay while they don't bet, like a
wallet on a profit leaderboard, so they're read again as soon as they do; bots, hedgers and settled neutral wallets
still go.
"""
from __future__ import annotations

import logging

from . import archive, prune
from .scoring import EXCLUDE_FLAGS

log = logging.getLogger(__name__)

PROFIT_BOARDS = ["lb:all:pnl", "lb:month:pnl", "lb:week:pnl", "lb:month:volume"]
LOW_ACTIVITY_BETS = 10  # bets with a closing price in 90 days; 50 are needed to be ranked
QUIET_BLOCK_DAYS = 30   # how long discovery leaves out a wallet removed for too little activity
SETTLED_BETS = 150      # a neutral wallet with this many bets with CLV, and lagged CLV within 1 SE of zero, is settled
WEAK_BETS = 50          # `--weak`: 150 until Dec 28, which left most of the wallets that lose to the close
EXTRA_DAYS = 7          # `--extras`: the watcher's trades older than this go, once their game has begun
NEUTRAL_BLOCK_DAYS = 60  # how long discovery leaves out a settled neutral wallet
PROVEN_LIFETIME_USD = 500_000  # as grading.PROVEN_LIFETIME_USD: our proven winners always stay
NIGHTLY_MAX_SHARE = 0.05  # the nightly removes at most this share of the wallets in one go; more waits for a look

PLAN = """
CREATE TEMP TABLE cleanup ON COMMIT DROP AS
WITH latest AS (SELECT wallet, role, n_clv, flags, n_settled, pnl, roi, lag_clv, lag_clv_se
                FROM scores WHERE day = (SELECT max(day) FROM scores)),
w AS (
    SELECT s.wallet, s.id, s.name, s.lb_pnl, s.active, s.last_synced_ts, l.role, l.n_clv, l.flags,
           l.n_settled, l.pnl, l.roi, l.lag_clv, l.lag_clv_se, s.discovered_via && %(boards)s::text[] AS on_board,
           'manual' = ANY(s.discovered_via) AS manual, 'hold' = ANY(s.discovered_via) AS hold
    FROM sources s LEFT JOIN latest l ON l.wallet = s.wallet
)
SELECT wallet, id, name, lb_pnl, n_settled, pnl, roi, lag_clv,
       CASE WHEN NOT active THEN 'bot: too many trades even on games'
            WHEN manual THEN NULL  -- sent by hand for review (sbmodel/review.py): kept whatever its record
            WHEN role = 'excluded' THEN 'bot or hedger: ' || array_to_string(
                ARRAY(SELECT f FROM unnest(flags) f WHERE f = ANY(%(exclude)s::text[]) ORDER BY f), ', ')
            WHEN %(weak)s AND role = 'neutral' AND n_clv >= %(weak_bets)s AND lag_clv < 0
                 AND coalesce(lb_pnl, 0) < %(proven)s AND NOT hold
                 THEN 'neutral: loses to the close over ' || n_clv || ' bets'
            WHEN role = 'neutral' AND n_clv >= %(settled)s AND lag_clv_se > 0 AND abs(lag_clv) < lag_clv_se
                 AND coalesce(lb_pnl, 0) < %(proven)s
                 THEN 'neutral: no edge either way over ' || n_clv || ' bets'
            WHEN on_board OR hold THEN NULL  -- quiet is fine: tracked again as soon as it bets
            WHEN role = 'thin' AND n_clv < %(low)s THEN 'low activity: under 10 bets in 90 days'
            WHEN role IS NULL AND last_synced_ts > 0
                 AND NOT EXISTS (SELECT 1 FROM picks p WHERE p.wallet_id = w.id) THEN 'no bets that count'
       END AS reason
FROM w
"""

ROLES_THAT_COUNT = ["tail", "light_tail", "fade"]  # a named wallet with one of these by now stays


def named_wallets(cur, wallets: list[str]) -> None:
    """Cut the plan (temp table cleanup) down to the named wallets, each with a reason, without those that count now."""
    cur.execute("""DELETE FROM cleanup c WHERE NOT c.wallet = ANY(%s) OR EXISTS (
                       SELECT 1 FROM scores s WHERE s.wallet = c.wallet AND s.role = ANY(%s)
                       AND s.day = (SELECT max(day) FROM scores))""", (wallets, ROLES_THAT_COUNT))
    cur.execute("""UPDATE cleanup c SET reason = coalesce(
                       (SELECT 'neutral: ' || CASE WHEN s.lag_clv < 0 THEN 'loses to the close' ELSE 'no clear edge' END
                               || ' over ' || s.n_clv || ' bets'
                        FROM scores s WHERE s.wallet = c.wallet AND s.role = 'neutral'
                        AND s.day = (SELECT max(day) FROM scores)), 'low activity: removed by hand')
                   WHERE reason IS NULL""")


def remove_wallets(conn, compact: bool = True, max_share: float | None = None, tidy: bool = True,
                   weak: bool = False, only: list[str] | None = None) -> dict:
    """Returns how many wallets were removed for each reason, how many are left, and the database size. With
    max_share (the nightly), nothing is removed if the plan takes more than that share of the wallets: a jump
    like that needs a look first (a manual cleanup run has no cap). tidy=False leaves the vacuum to the caller.
    weak=True removes the weak neutral wallets and no others; only=[...] the named wallets and no others."""
    params = {"boards": PROFIT_BOARDS, "exclude": sorted(EXCLUDE_FLAGS), "low": LOW_ACTIVITY_BETS,
              "settled": SETTLED_BETS, "proven": PROVEN_LIFETIME_USD, "weak": weak, "weak_bets": WEAK_BETS}
    before = conn.execute("SELECT count(*) AS n FROM sources").fetchone()["n"]
    with conn.cursor() as cur:
        cur.execute(PLAN, params)
        if only:
            named_wallets(cur, [w.lower() for w in only])
        cur.execute("DELETE FROM cleanup WHERE reason IS NULL"
                    + (" OR reason NOT LIKE 'neutral: loses to the close%'" if weak else ""))
        cur.execute("""SELECT split_part(reason, ':', 1) AS why, count(*) AS n FROM cleanup GROUP BY 1""")
        by_reason = {r["why"]: r["n"] for r in cur.fetchall()}
    planned = sum(by_reason.values())
    if not planned:
        conn.commit()
        return {"before": before, "removed": 0, "by_reason": {}, "left": before}
    if max_share is not None and planned > max(25, max_share * before):
        conn.rollback()
        log.warning("cleanup: %d wallets planned (%s), over the nightly's cap of %.0f%%; left for a manual run",
                    planned, by_reason, 100 * max_share)
        return {"before": before, "removed": 0, "held": planned, "by_reason": by_reason, "left": before}
    try:  # the rows go to the archive before anything is deleted; if they can't, nothing is
        archived = archive.keep(conn, "cleanup", {
            "picks": f"{archive.PICKS} JOIN cleanup c ON c.id = p.wallet_id",
            "sources": f"{archive.SOURCES} JOIN cleanup c ON c.id = s.id",
            "scores": f"{archive.SCORES} JOIN cleanup c ON c.wallet = sc.wallet",  # every day kept, as deleted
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
    if tidy:
        out["database_mb"] = round(prune.compact(conn) if compact else prune.vacuum(conn), 1)
    log.info("cleanup: %s", out)
    return out


def clear_extras(conn) -> dict:
    """Delete old rows that nothing reads any more, archived first, and no wallet, bet or price. A neutral wallet's scores
    from before the latest day (every reader takes the latest one; Mondays stay, to compare the weeks), and the trades the
    minute watcher saw over EXTRA_DAYS ago (sbmodel/fastwatch.sql: it adds up a wallet's buys of a side until the game
    begins) unless their game is still to come. Returns the rows deleted per table."""
    old = {"scores": """FROM scores x WHERE x.role = 'neutral' AND x.day < (SELECT max(day) FROM scores)
                        AND extract(isodow FROM x.day) <> 1"""}
    if conn.execute("SELECT to_regclass('public.fast_trades') AS t").fetchone()["t"]:
        old["fast_trades"] = f"""FROM fast_trades x WHERE x.seen_at < now() - interval '{EXTRA_DAYS} days'
                                 AND NOT EXISTS (SELECT 1 FROM markets m WHERE m.condition_id = x.condition_id
                                                 AND m.game_start > now())"""
    conn.commit()
    try:  # one snapshot, so the rows that go are the rows archived
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        archived = archive.keep(conn, "extras", {t: f"SELECT x.* {rows}" for t, rows in old.items()})
        out = {t: conn.execute(f"DELETE {rows}").rowcount for t, rows in old.items()}
        if out != archived:
            raise RuntimeError(f"extras: {archived} rows archived but {out} deleted")
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    prune.vacuum(conn, tuple(old))
    log.info("extras: %s", out)
    return out
