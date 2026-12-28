"""Keep the database small: drop what scoring never uses, then give the space back. Every row deleted here is
kept in the archive first (sbmodel/archive.py).

Run once after the switch to sides-and-totals-only storage; harmless (and quick) to run again.
"""
from __future__ import annotations

import logging
import math
import time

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
                          -- a paper bet, paper pick or shadow-log side still waiting for its result needs its market
                          AND NOT EXISTS (SELECT 1 FROM rule_picks rp
                                          WHERE rp.condition_id = m.condition_id AND rp.graded_at IS NULL
                                            AND (rp.verdict = 'BET' OR rp.game_start > now() - interval '10 days'))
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
                         AND NOT EXISTS (SELECT 1 FROM rule_picks rp
                                         WHERE rp.condition_id = m.condition_id AND rp.verdict = 'BET')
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


# Giving empty space back (Hasan, Dec 15: "carefully trim to make some room"). Deleted rows leave holes that new
# rows reuse, but the files keep their size, and the size of the files is what counts toward the free plan's
# 500 MB (and what sync's hold-back reads). On Dec 15, 67 MB of picks' 175 MB file was holes.
SHRINK_TABLES = ("picks", "tokens", "markets")  # too big to rewrite whole this close to the limit
SHRINK_MIN_MB = 8           # less than this to gain isn't worth moving rows for
SHRINK_CHUNK_PAGES = 1280   # rows of 10 MB of pages moved per round
SMALL_TABLE_MB = 40         # tables up to this size are rewritten whole (VACUUM FULL needs room for a copy)


def database_mb(conn, every_database: bool = True) -> float:
    """MiB used: all databases on the server (what the plan's limit counts) or only this one."""
    q = ("SELECT sum(pg_database_size(datname)) / 1048576.0 AS mb FROM pg_database" if every_database
         else "SELECT pg_database_size(current_database()) / 1048576.0 AS mb")
    return round(float(conn.execute(q).fetchone()["mb"]), 1)


def _pages(conn, table: str) -> int:
    return int(conn.execute("SELECT pg_relation_size(%s::regclass) / current_setting('block_size')::int AS n",
                            (table,)).fetchone()["n"])


def packed_pages(conn, table: str) -> int:
    """Pages the table's rows would fill packed tightly: each row rounded up to 8 bytes, plus its 4-byte line
    pointer, at 8,168 usable bytes a page."""
    b = conn.execute(f"SELECT coalesce(sum((pg_column_size(t.*) + 7) / 8 * 8 + 4), 0) AS b FROM {table} t"
                     ).fetchone()["b"]
    return math.ceil(float(b) / 8168)


def shrink(conn, table: str, chunk_pages: int = SHRINK_CHUNK_PAGES, min_mb: float = SHRINK_MIN_MB,
           max_rounds: int = 60, deadline: float | None = None) -> dict:
    """Give a table's empty space back without deleting anything and without room for a second copy of it.

    Each round moves the rows in the table's last pages into the holes earlier in it: one statement deletes them
    and inserts the same rows again, so a reader always sees every row, exactly as it was. VACUUM then cuts the
    emptied pages off the end of the file. Stops once the file is within a few percent of its rows' packed size,
    when two rounds in a row gain nothing, or if the move ever had to grow the file (no holes left to fill).
    Returns the file's MB before and after, rows moved and rounds."""
    conn.commit()
    conn.autocommit = True
    try:
        conn.execute(f"VACUUM {table}")  # the free space map up to date, and any empty pages at the end cut
        pages = _pages(conn, table)
        target = int(packed_pages(conn, table) * 1.04) + 16
        out = {"mb_before": round(pages * 8192 / 2**20, 1), "rows_moved": 0, "rounds": 0}
        stalls = 0
        if (pages - target) * 8192 / 2**20 >= min_mb:
            while pages > target and stalls < 2 and out["rounds"] < max_rounds:
                if deadline and time.time() > deadline:
                    break
                if database_mb(conn) + 2 * chunk_pages * 8192 / 2**20 > LIMIT_MIB:
                    log.warning("shrink %s: no room to move rows under %d MiB", table, LIMIT_MIB)
                    break
                first = max(target, pages - chunk_pages)
                cur = conn.execute(f"""WITH moved AS (DELETE FROM {table} WHERE ctid >= '({first},0)'::tid
                                                     RETURNING *)
                                       INSERT INTO {table} OVERRIDING SYSTEM VALUE SELECT * FROM moved""")
                out["rows_moved"] += cur.rowcount
                out["rounds"] += 1
                grew = _pages(conn, table) > pages
                conn.execute(f"VACUUM {table}")
                now = _pages(conn, table)
                stalls = stalls + 1 if now >= pages else 0
                pages = now
                if grew:  # the rows no longer fit in the holes: the table is as tight as this gets
                    break
        if out["rows_moved"]:
            conn.execute(f"ANALYZE {table}")  # the planner's page counts and row positions are new
        out["mb_after"] = round(pages * 8192 / 2**20, 1)
        log.info("shrink %s: %s", table, out)
        return out
    finally:
        conn.autocommit = False


def compact_small(conn, max_mb: float = SMALL_TABLE_MB) -> dict:
    """Rewrite each table under max_mb with a MB or more of file (VACUUM FULL: it takes a second or two each, and
    its copy is small). Returns MB given back per table."""
    rows = conn.execute(
        """SELECT c.relname AS t, pg_total_relation_size(c.oid) AS b FROM pg_class c
           JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE n.nspname = 'public' AND c.relkind = 'r'
             AND pg_total_relation_size(c.oid) BETWEEN 1048576 AND %s * 1048576
           ORDER BY 2""", (max_mb,)).fetchall()
    conn.commit()
    out = {}
    conn.autocommit = True
    try:
        for r in rows:
            # The copy holds only the rows that are left, so a table that has just lost most of them needs little room.
            left = min(1.0, packed_pages(conn, r["t"]) / max(1, _pages(conn, r["t"])))
            if database_mb(conn) + 2 * left * r["b"] / 2**20 > LIMIT_MIB:
                continue
            conn.execute(f"VACUUM (FULL, ANALYZE) {r['t']}")
            after = conn.execute("SELECT pg_total_relation_size(%s::regclass) AS b", (r["t"],)).fetchone()["b"]
            if r["b"] - after > 0:
                out[r["t"]] = round((r["b"] - after) / 2**20, 1)
    finally:
        conn.autocommit = False
    return out


def trim(conn, deadline: float | None = None) -> dict:
    """Give the database's empty space back, deleting no data: the small tables are rewritten whole, the big ones
    shrink in place (shrink), then bloated indexes are rebuilt. The nightly ends with it. Returns MiB before and
    after, for this database and for all of them."""
    out = {"db_mb_before": database_mb(conn, False), "all_mb_before": database_mb(conn)}
    out["small"] = compact_small(conn)
    out["shrunk"] = {t: shrink(conn, t, deadline=deadline) for t in SHRINK_TABLES}
    out["indexes"] = rebuild_bloated_indexes(conn)
    out["db_mb_after"] = database_mb(conn, False)
    out["all_mb_after"] = database_mb(conn)
    log.info("trim: %s", out)
    return out
