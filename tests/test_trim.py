"""Giving the database's empty space back without deleting anything (sbmodel/prune.py shrink and trim)."""
from sbmodel import prune

CHECKSUM = "SELECT count(*) AS n, md5(string_agg(p::text, ',' ORDER BY wallet_id, token)) AS h FROM picks p"


def _fill_with_holes(conn, wallets=60, tokens=500):
    conn.execute("""INSERT INTO picks (wallet_id, token, first_at, buy_shares, buy_usdc, avg_price, n_fills, lag_clv,
                                       settled, pnl)
                    SELECT w, t, 1700000000 + w * t, w * 1.5, t * 2.25, 0.4 + (w %% 7) / 100.0, 1 + t %% 5,
                           (t %% 11) - 5, t %% 3 = 0, w - t / 10.0
                    FROM generate_series(1, %s) w, generate_series(1, %s) t""", (wallets, tokens))
    # Holes all through the file, as the nightly's cleanup and retention leave them.
    conn.execute("DELETE FROM picks WHERE (wallet_id * 7 + token * 13) % 10 < 4")
    conn.commit()


def test_shrink_gives_the_holes_back_and_keeps_every_row(conn):
    _fill_with_holes(conn)
    before = dict(conn.execute(CHECKSUM).fetchone())
    conn.commit()
    pages = prune._pages(conn, "picks")
    packed = prune.packed_pages(conn, "picks")
    assert pages > 1.5 * packed  # 40% of the rows are gone, but the file hasn't shrunk

    out = prune.shrink(conn, "picks", chunk_pages=40, min_mb=0)
    assert dict(conn.execute(CHECKSUM).fetchone()) == before  # every row, exactly as it was
    after = prune._pages(conn, "picks")
    assert after <= packed * 1.04 + 16 and after < pages * 0.7
    assert out["rows_moved"] > 0 and out["mb_after"] < out["mb_before"]
    # The primary key still finds each row once.
    assert conn.execute("SELECT count(*) AS n FROM picks WHERE wallet_id = 3").fetchone()["n"] == sum(
        1 for t in range(1, 501) if (3 * 7 + t * 13) % 10 >= 4)

    # Packed already: nothing moves.
    again = prune.shrink(conn, "picks", chunk_pages=40, min_mb=0)
    assert again["rows_moved"] == 0 and again["mb_after"] == again["mb_before"]


def test_shrink_skips_a_small_gain(conn):
    _fill_with_holes(conn, wallets=10, tokens=100)
    out = prune.shrink(conn, "picks")  # under SHRINK_MIN_MB to gain
    assert out["rows_moved"] == 0 and out["rounds"] == 0


def test_trim_reports_sizes_and_deletes_nothing(conn):
    _fill_with_holes(conn)
    conn.execute("INSERT INTO sources (wallet) SELECT 'w' || g FROM generate_series(1, 5000) g")
    conn.execute("DELETE FROM sources WHERE id % 3 = 0")
    conn.commit()
    before = dict(conn.execute(CHECKSUM).fetchone())
    wallets = conn.execute("SELECT count(*) AS n FROM sources").fetchone()["n"]
    conn.commit()
    out = prune.trim(conn)
    assert set(out) == {"db_mb_before", "all_mb_before", "small", "shrunk", "indexes", "db_mb_after", "all_mb_after"}
    assert out["db_mb_after"] <= out["db_mb_before"] and set(out["shrunk"]) == set(prune.SHRINK_TABLES)
    assert dict(conn.execute(CHECKSUM).fetchone()) == before
    assert conn.execute("SELECT count(*) AS n FROM sources").fetchone()["n"] == wallets


def test_a_table_that_lost_most_of_its_rows_is_rewritten_near_the_limit(conn, monkeypatch):
    conn.execute("INSERT INTO sources (wallet) SELECT 'w' || g FROM generate_series(1, 40000) g")
    conn.commit()
    size = conn.execute("SELECT pg_total_relation_size('sources') / 1048576.0 AS mb").fetchone()["mb"]
    # Room for a copy of what's left once most rows are gone, and not for a copy of the whole table.
    monkeypatch.setattr(prune, "LIMIT_MIB", prune.database_mb(conn) + float(size))
    assert "sources" not in prune.compact_small(conn)
    conn.execute("DELETE FROM sources WHERE id % 10 <> 0")
    conn.commit()
    assert prune.compact_small(conn)["sources"] > 0.5 * float(size)
    assert conn.execute("SELECT count(*) AS n FROM sources").fetchone()["n"] == 4000
