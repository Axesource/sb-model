"""Keep the database small: drop what scoring never uses, then give the space back. Every row deleted here is
kept in the archive first (sbmodel/archive.py).

Run once after the switch to sides-and-totals-only storage; harmless (and quick) to run again.
"""
from __future__ import annotations

import logging

from . import archive, config

log = logging.getLogger(__name__)

NOT_MAIN = "NOT coalesce(m.market_type = ANY(%(main)s), false)"


def prune(conn) -> dict:
    """Every market (with its tokens, price fetches and picks) that is not a side or total, or that nobody holds a
    pick in. The rows go to the archive first (sbmodel/archive.py)."""
    with conn.cursor() as cur:
        cur.execute(f"""CREATE TEMP TABLE drop_markets ON COMMIT DROP AS
                        SELECT m.condition_id FROM markets m
                        WHERE ({NOT_MAIN}
                               OR NOT EXISTS (SELECT 1 FROM tokens t JOIN picks pk ON pk.token = t.id
                                              WHERE t.condition_id = m.condition_id))
                          -- a paper pick or shadow-log side still waiting for its result needs its market
                          AND NOT EXISTS (SELECT 1 FROM paper_picks pp
                                          WHERE pp.condition_id = m.condition_id AND pp.graded_at IS NULL)
                          AND NOT EXISTS (SELECT 1 FROM card_shadow cs
                                          WHERE cs.condition_id = m.condition_id AND cs.graded_at IS NULL)""",
                    {"main": list(config.MAIN_LINES)})
    return _drop_markets(conn, "prune")


def expire(conn, days: int) -> dict:
    """Games that started more than days ago: their picks, price histories, tokens and markets, archived first.
    Scoring reads only the last LOOKBACK_DAYS, so with days above it nothing the model uses goes. Markets in the
    paper log stay."""
    with conn.cursor() as cur:
        cur.execute("""CREATE TEMP TABLE drop_markets ON COMMIT DROP AS
                       SELECT m.condition_id FROM markets m
                       WHERE m.game_start < now() - make_interval(days => %s)
                         AND NOT EXISTS (SELECT 1 FROM paper_picks pp WHERE pp.condition_id = m.condition_id)
                         AND NOT EXISTS (SELECT 1 FROM card_shadow cs
                                         WHERE cs.condition_id = m.condition_id AND cs.graded_at IS NULL)""",
                    (days,))
    return _drop_markets(conn, "retention")


def _drop_markets(conn, label: str) -> dict:
    """Archive, then delete, the picks, price fetches, tokens and markets of the markets in drop_markets, and
    commit. If the archive can't be kept, roll back: nothing is deleted."""
    if not conn.execute("SELECT count(*) AS n FROM drop_markets").fetchone()["n"]:
        conn.commit()
        return {"picks": 0, "price_fetches": 0, "tokens": 0, "markets": 0}
    via_tokens = "JOIN tokens t ON t.id = {}.token JOIN drop_markets d ON d.condition_id = t.condition_id"
    try:
        archive.keep(conn, label, {
            "picks": f"{archive.PICKS} {via_tokens.format('p')}",
            "price_fetches": f"{archive.PRICE_FETCHES} {via_tokens.format('pf')}",
            "tokens": f"{archive.TOKENS} JOIN drop_markets d ON d.condition_id = t.condition_id",
            "markets": f"{archive.MARKETS} JOIN drop_markets d ON d.condition_id = m.condition_id",
        })
    except Exception:
        conn.rollback()
        raise
    out = {}
    with conn.cursor() as cur:
        cur.execute("""DELETE FROM picks pk USING tokens t, drop_markets d
                       WHERE pk.token = t.id AND t.condition_id = d.condition_id""")
        out["picks"] = cur.rowcount
        cur.execute("""DELETE FROM price_fetches pf USING tokens t, drop_markets d
                       WHERE pf.token = t.id AND t.condition_id = d.condition_id""")
        out["price_fetches"] = cur.rowcount
        cur.execute("DELETE FROM tokens t USING drop_markets d WHERE t.condition_id = d.condition_id")
        out["tokens"] = cur.rowcount
        # The foreign key would be checked once per deleted market (slow on a small database): drop it for the
        # delete, then check it once for the whole table.
        cur.execute("ALTER TABLE tokens DROP CONSTRAINT IF EXISTS tokens_condition_id_fkey")
        cur.execute("DELETE FROM markets m USING drop_markets d WHERE m.condition_id = d.condition_id")
        out["markets"] = cur.rowcount
        cur.execute("""ALTER TABLE tokens ADD CONSTRAINT tokens_condition_id_fkey
                       FOREIGN KEY (condition_id) REFERENCES markets (condition_id) NOT VALID""")
        cur.execute("ALTER TABLE tokens VALIDATE CONSTRAINT tokens_condition_id_fkey")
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


# Bytes per row of the main indexes right after they were rebuilt (Dec 13). The sync's upserts bloat them: by
# then they had grown to 1.5 to 2 times these sizes, 56 MB in all. An index past REBUILD_AT times its fresh
# size is rebuilt by the nightly.
FRESH_BYTES_PER_ROW = {"picks_pkey": 22.5, "picks_token": 11.9, "tokens_token_id_key": 105.7,
                       "tokens_condition": 57.1, "markets_pkey": 95.7, "price_fetches_pkey": 22.5}
REBUILD_AT = 1.4
LIMIT_MIB = 495  # never let the database pass this while a new copy of an index is built (read-only at 500)


def rebuild_bloated_indexes(conn, fresh: dict | None = None) -> dict:
    """REINDEX CONCURRENTLY (reads and writes go on meanwhile) each main index that has bloated past REBUILD_AT
    times its fresh size, smallest first, if the database has room for the new copy while it's built. Deletes
    no data. Returns MB freed per index."""
    fresh = fresh or FRESH_BYTES_PER_ROW
    out = {}
    conn.commit()
    conn.autocommit = True
    try:
        rows = conn.execute(
            """SELECT c.relname AS idx, pg_relation_size(c.oid) AS bytes, greatest(t.reltuples, 1) AS n
               FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid JOIN pg_class t ON t.oid = i.indrelid
               WHERE c.relname = ANY(%s) AND i.indisvalid""", (list(fresh),)).fetchall()
        for r in sorted(rows, key=lambda r: r["bytes"]):
            new = fresh[r["idx"]] * r["n"]
            if r["bytes"] < REBUILD_AT * new:
                continue
            total = conn.execute("SELECT sum(pg_database_size(datname))::bigint AS b FROM pg_database").fetchone()["b"]
            if (total + new) / 2**20 > LIMIT_MIB:
                log.warning("no room to rebuild %s (%.0f MB) under %d MiB", r["idx"], r["bytes"] / 1e6, LIMIT_MIB)
                continue
            try:
                conn.execute(f"REINDEX INDEX CONCURRENTLY public.{r['idx']}")
            except Exception:
                log.exception("rebuilding %s failed; dropping its half-built copy", r["idx"])
                conn.execute(f"DROP INDEX CONCURRENTLY IF EXISTS public.{r['idx']}_ccnew")
                continue
            after = conn.execute("SELECT pg_relation_size(%s::regclass) AS b", (r["idx"],)).fetchone()["b"]
            out[r["idx"]] = round((r["bytes"] - after) / 1e6, 1)
    finally:
        conn.autocommit = False
    return out
