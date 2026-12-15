"""The ask bets replayed as resting buys at the bid (sbmodel/simbids.py, Hasan's ask of Dec 15)."""
from datetime import datetime, timedelta, timezone

import pytest
from test_grading import _settle_spurs, _spurs_game
from test_pipeline import FakeClient

from sbmodel import grading, simbids


def test_best_bid_from_the_midpoint():
    assert simbids.est_bid(0.445) == 0.44      # a book a cent wide: half a cent below the midpoint
    assert simbids.est_bid(0.555) == 0.55
    assert simbids.est_bid(0.50) == 0.49       # two cents wide: a cent below
    assert simbids.est_bid(0.185) == 0.18


def test_an_ask_bet_replayed_at_the_bid(conn):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    _spurs_game(conn, now + timedelta(hours=10), now - timedelta(hours=3))
    conn.execute("UPDATE model_params SET value = 0 WHERE key = 'resting_bids'")
    conn.commit()
    assert grading.log_picks(conn)["new_picks"] == 1
    gs = _settle_spurs(conn)
    placed = gs - 5 * 3600

    class Graded(FakeClient):
        def price_history(self, token_id, start, end, bucket):
            return [{"timestamp": gs - 3600, "price": 0.55}, {"timestamp": gs - 120, "price": 0.57}]

    assert grading.grade(conn, Graded())["graded"] == 1
    # Logged as the bets before Dec 14 were: the book a cent wide around 50.5 and no bid kept.
    conn.execute("UPDATE paper_picks SET bid = NULL, mid = 0.505")
    conn.commit()
    p = conn.execute("SELECT * FROM paper_picks").fetchone()
    assert p["entry"] == "ask" and p["clv_pts"] == pytest.approx(100 * (0.57 - 0.5125), abs=1e-3)

    class NeverDown(FakeClient):  # 49c a moment before the bet went in, never 50c after it
        def price_history(self, token_id, start, end, bucket):
            return [{"timestamp": placed - 30, "price": 0.49}, {"timestamp": placed + 600, "price": 0.53},
                    {"timestamp": gs - 120, "price": 0.57}]

    out, s = simbids.simulate(conn, NeverDown())
    assert len(out) == 1 and out[0]["bid"] == 0.50 and not out[0]["filled"] and out[0]["pnl_bid"] == 0
    assert out[0]["clv_bid"] == pytest.approx(7.0) and out[0]["close"] == 0.57
    assert s["ask_bets"] == 1 and s["filled"] == 0 and s["at_the_bid"] == {"bets": 0}
    assert s["every_bid_filled"]["clv"] == 7.0 and s["closes_changed"] == 0
    assert s["at_the_ask"]["clv"] == s["record_now"]["clv"] == pytest.approx(5.75, abs=0.01)
    assert s["record_replayed"] == {"bets": 0}

    class Dips(FakeClient):  # down to 50c an hour after the bet went in, never to 49c
        def price_history(self, token_id, start, end, bucket):
            return [{"timestamp": placed + 3600, "price": 0.50}, {"timestamp": gs - 120, "price": 0.57}]

    out, s = simbids.simulate(conn, Dips())
    assert out[0]["filled"] and not out[0]["filled_strict"]
    assert s["filled"] == 1 and s["filled_strict"] == 0
    bid = s["at_the_bid"]
    assert bid["bets"] == 1 and bid["clv"] == 7.0 and bid["won_pct"] == 100 and bid["roi_pct"] == 100
    assert bid["pnl"] == pytest.approx(p["stake"]) and s["record_replayed"]["clv"] == 7.0
    # Read-only: the paper log is as it was.
    assert conn.execute("SELECT clv_pts, entry, bid FROM paper_picks").fetchone() == {
        "clv_pts": p["clv_pts"], "entry": "ask", "bid": None}
