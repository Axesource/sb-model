"""The track record's Discord channel (sbmodel/discord_record.py)."""
from datetime import datetime, timezone

import pytest

from sbmodel import discord_record as dr
from test_discord import URL, FakeHttp

EARLY = datetime(2026, 12, 26, 12, tzinfo=timezone.utc)    # 7 AM Toronto
LATE = datetime(2026, 12, 26, 15, tzinfo=timezone.utc)     # 10 AM Toronto


def _bet(conn, token, payout=None, stake=100, price=0.5, filled=True, clv=0.02, sport="nba", start=0, decided=0,
         verdict="BET", graded=True):
    """A bet on a game `start` hours after the first; settled when it has a payout."""
    pnl = None if payout is None else stake * (payout / price - 1) if filled else 0
    conn.execute(
        """INSERT INTO rule_picks (token_id, condition_id, decided_at, game_start, sport, event_title, question,
                                   market_type, outcome, verdict, check_code, decided_by, my_price, stake, filled, clv,
                                   payout, pnl, graded_at)
           VALUES (%s, %s, to_timestamp(1798190000 + %s), to_timestamp(1798200000 + 3600 * %s), %s, 'Heat vs. Magic',
                   'Heat vs. Magic', 'moneyline', 'Heat', %s, 'passed', 'why', %s, %s, %s, %s, %s, %s,
                   CASE WHEN %s THEN now() END)""",
        (token, "c" + token, decided, start, sport, verdict, price, stake, filled, clv, payout, pnl,
         payout is not None and graded))
    conn.commit()


@pytest.fixture()
def start(conn):
    conn.execute("""INSERT INTO model_params (key, value, note) VALUES ('paper_start', 1798190000, '')
                    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""")
    conn.commit()


def _fields(body):
    return {f["name"]: f["value"] for f in body["embeds"][-1]["fields"]}


def test_the_record(conn, start):
    _bet(conn, "w1", 1, stake=200, start=0)                       # +200
    _bet(conn, "l1", 0, stake=300, start=1, clv=-0.01)            # -300, the biggest fall so far
    _bet(conn, "l2", 0, stake=50, start=2, sport="nfl")           # -50
    _bet(conn, "w2", 1, stake=100, price=0.4, start=3)            # +150
    _bet(conn, "void", 0.5, stake=100, price=0.4, start=4)        # +25, no pick for the win rate
    _bet(conn, "missed", 1, filled=False)                         # never filled: no bet
    _bet(conn, "old", 0, stake=500, decided=-60)                  # before the restart
    _bet(conn, "skip", 1, verdict="SKIP")
    _bet(conn, "open", stake=80, filled=None, start=9)
    _bet(conn, "live", stake=70, start=9)
    http = FakeHttp()
    assert dr.send_record(conn, URL, http, now=EARLY) == {"posted": True, "settled": 5, "daily": False}
    (body,) = http.posts
    assert body["content"] == "Record: 2–2–1, +0.25u (+$25.00)"
    f = _fields(body)
    assert f["Net units"] == "+0.25u" and f["Cash"] == "+$25.00" and f["ROI"] == "+3.3%"      # 25 / 750
    assert f["Win rate"] == "50.0%" and f["Settled bets"] == "5" and f["Bankroll"] == "$10,025.00"
    assert f["Streak"] == "W1" and f["Biggest drawdown"] == "−$350.00" and f["Average stake"] == "$150"
    assert f["Closing line value"] == "+1.25%, beat the close 75%"
    assert f["Open bets"] == "2, $150 ($70 filled)"
    assert f["By sport"] == "NBA: 2–1, +0.75u\nNFL: 0–1, −0.50u"
    assert body["embeds"][0]["title"] == "5 bets settled: +$25.00"
    assert "**Lost −$300.00**: Heat to win at 50¢, $300 (NBA, Heat vs. Magic)" in body["embeds"][0]["description"]


def test_each_settled_bet_and_day_is_posted_once(conn, start):
    _bet(conn, "a", 1)
    assert "error" in dr.send_record(conn, URL, FakeHttp(500), now=EARLY)
    http = FakeHttp()
    assert dr.send_record(conn, URL, http, now=EARLY)["settled"] == 1
    assert dr.send_record(conn, URL, http, now=EARLY) == {"posted": False}
    assert dr.send_record(conn, URL, http, now=LATE) == {"posted": True, "settled": 0, "daily": True}
    assert dr.send_record(conn, URL, http, now=LATE) == {"posted": False}
    assert [p["content"].split(":")[0] for p in http.posts] == ["Record", "Daily record"]
    assert len(http.posts[1]["embeds"]) == 1


def test_nothing_settled_yet(conn, start):
    _bet(conn, "old", 0, decided=-60)
    assert dr.send_record(conn, URL, FakeHttp(), now=LATE) == {"posted": False}     # no bets since the restart
    http = FakeHttp()
    assert "0–0" in dr.send_now(conn, URL, http)
    assert _fields(http.posts[0])["Win rate"] == "none yet"


def test_a_long_list_stays_within_discords_limits(conn, start):
    for i in range(40):
        _bet(conn, f"t{i}", i % 2, start=i, sport=f"sport{i:02d}")
    conn.execute("UPDATE rule_picks SET outcome = repeat('_', 400), event_title = repeat('*', 400)")
    conn.commit()
    http = FakeHttp()
    assert dr.send_record(conn, URL, http, now=LATE)["settled"] == 40
    body = http.posts[0]
    assert "and 30 more" in body["embeds"][0]["description"] and len(body["embeds"][0]["description"]) <= 4096
    size = sum(len(e["title"]) + len(e["description"]) + len(e.get("footer", {}).get("text", ""))
               + sum(len(f["name"]) + len(f["value"]) for f in e.get("fields", [])) for e in body["embeds"])
    assert size <= 6000 and all(len(f["value"]) <= 1024 for f in body["embeds"][1]["fields"])


def test_errors_hide_the_address_and_no_secret_sends_nothing(conn, start, monkeypatch, caplog):
    _bet(conn, "a", 1)
    assert dr.send_record(conn, "not-a-webhook-secret")["error"] == \
        "DISCORD_RECORD_WEBHOOK_URL isn't a Discord webhook address"
    assert "not-a-webhook" not in caplog.text
    monkeypatch.delenv(dr.SECRET, raising=False)
    assert "off" in dr.send_record(None)
