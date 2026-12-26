"""The strict rule (sbmodel/strict.py), its log beside the live rules, and the record report (sbmodel/rulerecord.py)."""
import time

import pytest
from test_rules import PRM, Books, News, _setup, bettor, record

from sbmodel import rulerecord, rules
from sbmodel import strict as S

CELL = ("nba", "spreads")
GOOD = {"copy_z": {CELL: 2.6}, "per_day": 4, "both_pct": 1.0}


@pytest.mark.parametrize("st, hours, net, check", [
    (GOOD, 8, 1, None),
    (dict(GOOD, copy_z={CELL: 2.4}), 8, 1, "copyable"),   # 2.5 standard errors
    (dict(GOOD, copy_z={("nfl", "spreads"): 9}), 8, 1, "copyable"),   # another sport's record doesn't count
    (dict(GOOD, per_day=21), 8, 1, "busy"),
    (dict(GOOD, both_pct=6), 8, 1, "both_often"),
    (GOOD, 0.5, 1, None),             # no limit on the hours left (Hasan, Dec 25)
    (GOOD, 8, 0, "outvoted"),
    ({}, None, None, "copyable"),
])
def test_each_strict_test(st, hours, net, check):
    r = S.check(st, CELL, hours, net, PRM)
    assert r["check"] == check and (r["fails"] is None) == (check is None)


def test_the_hours_test_is_off_until_it_is_set():
    assert S.check(GOOD, CELL, None, 1, PRM)["check"] is None
    on = dict(PRM, strict_min_hours=6)
    assert [S.check(GOOD, CELL, h, 1, on)["check"] for h in (6, 5.9, None)] == [None, "late", "late"]


def test_z_score():
    assert S.z_score([1, 2, 3]) == pytest.approx(2 / (1 / 3 ** 0.5))
    assert S.z_score([1]) is None and S.z_score([2, 2]) is None


def test_it_decides_only_when_switched_on():
    now, st = time.time(), dict(record(), copy_z={CELL: 0.5}, per_day=4)
    r = rules.check_bettor(bettor(), st, 0.49, now, False, PRM, now, None, 8, 1)
    assert r["check"] is None and r["base_ok"] and r["strict"]["check"] == "copyable"
    on = dict(PRM, rule_strict=1)
    r = rules.check_bettor(bettor(), st, 0.49, now, False, on, now, None, 8, 1)
    assert r["check"] == "copyable" and r["base_ok"]
    # A side Hasan's rules already refuse keeps their reason.
    assert rules.check_bettor(bettor(stake=1), st, 0.49, now, False, on, now, None, 8, 1)["check"] == "size"


def test_net_tails():
    def tail(w, token, stake=100):
        return {"wallet": w, "condition_id": "m", "token_id": token, "stake": stake, "median_stake": 100}
    stats = {w: {"both_pct": 0} for w in "abc"} | {"hedger": {"both_pct": 50}}
    net = S.net_tails([tail("a", "yes"), tail("b", "yes", 50), tail("c", "no", 10), tail("hedger", "no")], stats, 10)
    # b is under its usual size, so it doesn't count for; c counts against at any size; the hedger never counts.
    assert net("yes", "m") == 0
    assert net("no", "m") == -2
    assert net("elsewhere", "other") == 0


def _strict_on(conn):
    conn.execute("INSERT INTO model_params (key, value) VALUES ('rule_strict', 1) "
                 "ON CONFLICT (key) DO UPDATE SET value = 1")
    conn.commit()


def _played(conn, books, hours_ago_filled):
    now = int(time.time())
    gs = now - 3600
    conn.execute("UPDATE rule_picks SET game_start = to_timestamp(%s), decided_at = to_timestamp(%s)", (gs, gs - 36000))
    conn.execute("UPDATE markets SET game_start = to_timestamp(%s), closed = true, payouts = '{1,0}'"
                 " WHERE condition_id IN ('up', 'up2')", (gs,))
    conn.commit()
    books.prices = {t: [(gs - 9 * 3600, 0.55), (gs - int(hours_ago_filled * 3600), 0.48), (gs - 60, 0.53)]
                    for t in ("upA", "up2A")}


def test_the_live_rules_are_unchanged_while_it_is_off_and_every_side_is_logged(conn):
    _setup(conn)
    books = Books({"upA": 0.49, "up2A": 0.493})
    rules.run(conn, books, News(False))
    n = conn.execute("SELECT count(*) AS n FROM rule_picks").fetchone()["n"]
    x = {r["token_id"]: r for r in conn.execute("SELECT * FROM rule_extras")}
    assert n == len(x) == 2
    a = x["upA"]
    assert conn.execute("SELECT verdict FROM rule_picks WHERE token_id = 'upA'").fetchone()["verdict"] == "BET"
    # 40 bets 2c up and 20 2c down: 0.67c on average, 2.7 standard errors.
    assert a["base_ok"] and a["strict_ok"] and a["copy_z"] == pytest.approx(2.72, abs=0.02)
    assert a["mid"] == pytest.approx(0.50) and a["net_tails"] == 2 and 9.9 < a["hours_left"] < 10.1
    assert a["expire_s"] == 0
    # It dips to 48c half an hour before the start: filled, and below the 49c buy.
    _played(conn, books, 0.5)
    rules.grade(conn, books)
    assert conn.execute("SELECT filled FROM rule_picks WHERE token_id = 'upA'").fetchone()["filled"]
    assert conn.execute("SELECT filled_below FROM rule_extras WHERE token_id = 'upA'").fetchone()["filled_below"]
    out = rulerecord.print_record(conn)
    assert out["bets, filled"]["bets"] == out["strict keeps, filled"]["bets"] == 2
    assert out["bets, filled"]["games"] == 1 and out["bets, filled"]["clv_se"] is None


def test_an_unfilled_buy_expires_before_the_start_when_it_is_on(conn):
    _setup(conn)
    _strict_on(conn)
    conn.execute("INSERT INTO model_params (key, value) VALUES ('strict_expire_min', 60)")
    conn.commit()
    books = Books({"upA": 0.49})
    rules.run(conn, books, News(False))
    a = conn.execute("SELECT * FROM rule_picks WHERE token_id = 'upA'").fetchone()
    assert a["verdict"] == "BET" and a["decided_by"].endswith("the buy expires 60 minutes before the start")
    _played(conn, books, 0.5)   # the dip comes after the buy expired
    rules.grade(conn, books)
    a = conn.execute("SELECT * FROM rule_picks WHERE token_id = 'upA'").fetchone()
    assert a["filled"] is False and a["pnl"] == 0 and a["clv"] is not None


def test_a_missing_table_stops_nothing(conn):
    _setup(conn)
    conn.execute("DROP TABLE rule_extras")
    conn.commit()
    books = Books({"upA": 0.49})
    out = rules.run(conn, books, News(False))
    assert out["new_bets"] == 1
    _played(conn, books, 2)
    assert rules.grade(conn, books)["filled"] == 1
    assert rulerecord.print_record(conn)["bets, filled"]["bets"] == 1


def test_errors_are_by_game():
    mean, se, games = rulerecord.clustered([1, 1, -1, -1], ["a", "a", "b", "b"])
    assert mean == 0 and games == 2 and se == pytest.approx((2 * 8) ** 0.5 / 4)
    # The same four on four games: a smaller error.
    assert rulerecord.clustered([1, 1, -1, -1], list("abcd"))[1] < se
    assert rulerecord.clustered([], [])[0] is None
    assert rulerecord.bets_needed(0.02, 1.0) == 10_000 and rulerecord.bets_needed(0, 1) is None
    assert rulerecord.go_live({"games": 99, "clv": 9, "clv_se": 0.1})[0] is False
    assert rulerecord.go_live({"games": 100, "clv": 2, "clv_se": 0.5})[0] is True
    assert rulerecord.go_live({"games": 100, "clv": 2, "clv_se": 1.5})[0] is False
