"""The schema step waits out another job's locks instead of failing the run."""
import os
import threading
import re
import time
from pathlib import Path

import psycopg
import pytest

from sbmodel import db


def test_init_schema_waits_out_a_lock(conn):
    other = psycopg.connect(os.environ["TEST_DATABASE_URL"])
    other.execute("SELECT 1 FROM price_fetches LIMIT 1")  # holds a lock on the table until it commits
    threading.Timer(1.5, other.commit).start()
    t0 = time.time()
    db.init_schema(conn, lock_wait="300ms", pause=0.5)
    assert time.time() - t0 >= 1.0  # it had to wait for the other job, and then went through
    assert conn.execute("SELECT count(*) AS n FROM model_params").fetchone()["n"] > 0
    other.close()


def test_init_schema_gives_up_after_its_tries(conn):
    other = psycopg.connect(os.environ["TEST_DATABASE_URL"])
    other.execute("SELECT 1 FROM price_fetches LIMIT 1")
    with pytest.raises(psycopg.errors.LockNotAvailable):
        db.init_schema(conn, tries=2, lock_wait="200ms", pause=0.1)
    other.rollback()
    other.close()
    db.init_schema(conn)  # and the connection is still usable afterwards


def test_backup_slots_skip_after_a_finished_nightly(conn):
    assert db.recent_nightly(conn) is None
    db.record_run(conn, "nightly", time.time() - 3 * 3600)
    assert db.recent_nightly(conn) is not None
    conn.execute("UPDATE pipeline_runs SET finished_at = now() - interval '13 hours'")
    conn.commit()
    assert db.recent_nightly(conn) is None  # yesterday's run doesn't count for today's slots
    conn.execute("DROP TABLE pipeline_runs")
    conn.commit()
    assert db.recent_nightly(conn) is None  # before the schema has the table, the backup slot just runs


def test_an_hourly_scan_skips_when_one_just_finished_and_never_counts_as_a_nightly(conn, monkeypatch):
    from sbmodel import __main__ as cli

    class Synced(Exception):
        pass

    def sync_all(*a, **k):
        raise Synced

    monkeypatch.setattr(cli.db, "connect", lambda: conn)
    monkeypatch.setattr(cli.sync, "sync_all", sync_all)
    db.record_run(conn, "pregame", time.time() - 240)
    cli.main(["pregame", "--if-stale"])                      # one finished just now: nothing to do
    assert db.recent_nightly(conn) is None                   # a scan never stands in for the nightly
    with pytest.raises(Synced):
        cli.main(["pregame"])                                # one asked for by name always runs
    conn.execute("UPDATE pipeline_runs SET finished_at = now() - interval '31 minutes'")
    conn.commit()
    with pytest.raises(Synced):
        cli.main(["pregame", "--if-stale"])


def test_the_hourly_slots_only_ever_run_a_scan():
    text = (Path(__file__).parents[1] / ".github/workflows/nightly.yml").read_text()
    slots = re.findall(r'- cron: "([^"]+)"', text)
    hourly = [s for s in slots if s.endswith(" * * * *")]
    assert len(hourly) == 6 and len(slots) - len(hourly) == 3   # the other three are "auto", the nightly's backup
    assert "endsWith(github.event.schedule, ' * * * *') && 'pregame'" in text   # new bets only: never the nightly
    assert "endsWith(github.event.schedule, ' * * * *') && '--if-stale'" in text


def test_a_scheduled_run_starts_the_nightly_only_when_it_is_due(conn):
    assert db.nightly_due(conn, hour=9)        # none yet: due in the morning window
    assert db.nightly_due(conn, hour=3)        # and at any hour, since none ran in 30 hours
    db.record_run(conn, "nightly", time.time() - 3600)
    for age, morning, night in ((10, False, False), (25, True, False), (31, True, True)):
        conn.execute("UPDATE pipeline_runs SET finished_at = now() - make_interval(hours => %s)", (age,))
        conn.commit()
        assert db.nightly_due(conn, hour=9) is morning and db.nightly_due(conn, hour=3) is night, age


def test_bloated_indexes_are_rebuilt_and_fresh_ones_left_alone(conn):
    from sbmodel import prune
    conn.execute("INSERT INTO markets (condition_id) SELECT 'c' || g FROM generate_series(1, 3000) g")
    conn.execute("INSERT INTO tokens (token_id, condition_id, outcome_index) SELECT 't' || g, 'c' || g, 0"
                 " FROM generate_series(1, 3000) g")
    conn.execute("UPDATE tokens SET condition_id = condition_id")   # every index entry written twice
    conn.commit()
    prune.vacuum(conn, tables=("tokens",))
    # Fresh sizes set far below what the bloated index takes: it gets rebuilt; one with a generous size doesn't.
    freed = prune.rebuild_bloated_indexes(conn, fresh={"tokens_condition": 1.0, "tokens_token_id_key": 10_000})
    assert list(freed) == ["tokens_condition"] and freed["tokens_condition"] >= 0
    assert conn.execute("SELECT bool_and(indisvalid) AS ok FROM pg_index").fetchone()["ok"]
    assert conn.execute("SELECT count(*) AS n FROM tokens WHERE condition_id = 'c7'").fetchone()["n"] == 1


def test_every_table_has_row_level_security(conn):
    conn.execute("CREATE TABLE added_later (id int)")
    conn.commit()
    db.init_schema(conn)
    rows = conn.execute("""SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace
                           AND relkind IN ('r', 'p') AND NOT relrowsecurity""").fetchall()
    assert rows == []
