"""Keep the database small: drop what scoring never uses, then give the space back.

Run once after the switch to sides-and-totals-only storage; harmless (and quick) to run again.
"""
from __future__ import annotations

import logging

from . import config

log = logging.getLogger(__name__)

NOT_MAIN = "NOT coalesce(m.market_type = ANY(%(main)s), false)"


def prune(conn) -> dict:
    """Picks on props and other side markets, then every market (with its tokens and price fetches) that is
    not a side or total or that nobody holds a pick in."""
    p = {"main": list(config.MAIN_LINES)}
    out = {}
    with conn.cursor() as cur:
        cur.execute(f"""DELETE FROM picks pk USING tokens t, markets m
                        WHERE pk.token = t.id AND m.condition_id = t.condition_id AND {NOT_MAIN}""", p)
        out["picks"] = cur.rowcount
        cur.execute(f"""CREATE TEMP TABLE prune_markets ON COMMIT DROP AS
                        SELECT m.condition_id FROM markets m
                        WHERE ({NOT_MAIN}
                               OR NOT EXISTS (SELECT 1 FROM tokens t JOIN picks pk ON pk.token = t.id
                                              WHERE t.condition_id = m.condition_id))
                          -- a paper pick still waiting for its result needs its market
                          AND NOT EXISTS (SELECT 1 FROM paper_picks pp
                                          WHERE pp.condition_id = m.condition_id AND pp.graded_at IS NULL)""", p)
        cur.execute("""DELETE FROM price_fetches pf USING tokens t, prune_markets d
                       WHERE pf.token = t.id AND t.condition_id = d.condition_id""")
        out["price_fetches"] = cur.rowcount
        cur.execute("DELETE FROM tokens t USING prune_markets d WHERE t.condition_id = d.condition_id")
        out["tokens"] = cur.rowcount
        # The foreign key would be checked once per deleted market (slow on a small database): drop it for the
        # delete, then check it once for the whole table.
        cur.execute("ALTER TABLE tokens DROP CONSTRAINT IF EXISTS tokens_condition_id_fkey")
        cur.execute("DELETE FROM markets m USING prune_markets d WHERE m.condition_id = d.condition_id")
        out["markets"] = cur.rowcount
        cur.execute("""ALTER TABLE tokens ADD CONSTRAINT tokens_condition_id_fkey
                       FOREIGN KEY (condition_id) REFERENCES markets (condition_id) NOT VALID""")
        cur.execute("ALTER TABLE tokens VALIDATE CONSTRAINT tokens_condition_id_fkey")
    conn.commit()
    return out


def expire(conn, days: int) -> dict:
    """Games that started more than days ago: their picks, price histories, tokens and markets. Scoring reads only
    the last LOOKBACK_DAYS, so with days above it nothing the model uses goes. Markets in the paper log stay."""
    out = {}
    with conn.cursor() as cur:
        cur.execute("""CREATE TEMP TABLE expire_markets ON COMMIT DROP AS
                       SELECT m.condition_id FROM markets m
                       WHERE m.game_start < now() - make_interval(days => %s)
                         AND NOT EXISTS (SELECT 1 FROM paper_picks pp WHERE pp.condition_id = m.condition_id)""",
                    (days,))
        cur.execute("""DELETE FROM picks pk USING tokens t, expire_markets d
                       WHERE pk.token = t.id AND t.condition_id = d.condition_id""")
        out["picks"] = cur.rowcount
        cur.execute("""DELETE FROM price_fetches pf USING tokens t, expire_markets d
                       WHERE pf.token = t.id AND t.condition_id = d.condition_id""")
        out["price_fetches"] = cur.rowcount
        cur.execute("DELETE FROM tokens t USING expire_markets d WHERE t.condition_id = d.condition_id")
        out["tokens"] = cur.rowcount
        cur.execute("DELETE FROM markets m USING expire_markets d WHERE m.condition_id = d.condition_id")
        out["markets"] = cur.rowcount
    conn.commit()
    return out


def compact(conn, tables=("picks", "tokens", "markets", "price_fetches", "scores")) -> float:
    """Rewrite the tables so deleted rows stop counting toward the database size (VACUUM FULL locks each
    table while it runs). Returns the database size in MB afterwards."""
    conn.commit()
    conn.autocommit = True
    try:
        for t in tables:
            conn.execute(f"VACUUM (FULL, ANALYZE) {t}")
            log.info("compacted %s", t)
    finally:
        conn.autocommit = False
    return conn.execute("SELECT pg_database_size(current_database()) / 1e6 AS mb").fetchone()["mb"]


def vacuum(conn, tables=("picks", "tokens", "markets", "price_fetches", "scores")) -> float:
    """Mark deleted rows' space free for new rows without rewriting the tables. The files don't shrink, so the
    database size stays where it is, but it stops growing until that space is used again. Unlike compact, it
    never needs room for a second copy of a table: near the free plan's 500 MB limit, compact's copy of picks
    alone (about 200 MB) would take the database over it while it runs. Returns the database size in MB."""
    conn.commit()
    conn.autocommit = True
    try:
        for t in tables:
            conn.execute(f"VACUUM (ANALYZE) {t}")
            log.info("vacuumed %s", t)
    finally:
        conn.autocommit = False
    return conn.execute("SELECT pg_database_size(current_database()) / 1e6 AS mb").fetchone()["mb"]
