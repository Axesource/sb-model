"""Reflex picks on Discord (sbmodel/reflex.py): each pick and each result once, a failed send tried again, graded by the
final score, and the rules' record left alone."""
from datetime import datetime, timedelta, timezone

import pytest

from sbmodel import discord_record, reflex
from sbmodel.espn import Espn
from test_discord import URL, FakeHttp

def _pick(conn, id, side="Blue Jackets", kind="moneyline", line=None, odds=116, stake=200, grade="A", hours=5,
          away="Blue Jackets", home="Canadiens", sport="nhl"):
    conn.execute(
        """INSERT INTO reflex_picks (id, placed_at, game_start, sport, away, home, market_type, side, line, grade, stake,
                                     odds, book, win_chance, big_bets, resting)
           VALUES (%s, now(), now() + make_interval(hours => %s), %s, %s, %s, %s, %s, %s, %s, %s, %s, 'Caesars', 0.456,
                   '91%% (8-2)', '57%%')""",
        (id, hours, sport, away, home, kind, side, line, grade, stake, odds))
    conn.commit()

class Board(Espn):
    """ESPN with one game on it, which started five hours ago."""

    def __init__(self, away=("29", "Columbus Blue Jackets"), home=("10", "Montreal Canadiens"), points=(3, 2),
                 name="STATUS_FINAL", completed=True):
        super().__init__(http=object())
        start = (datetime.now(timezone.utc) - timedelta(hours=5)).strftime("%Y-%m-%dT%H:%MZ")
        self.events = [{"id": "7", "date": start, "competitions": [{
            "date": start, "status": {"type": {"name": name, "completed": completed}},
            "competitors": [{"homeAway": side, "score": str(p), "team": {"id": i, "displayName": n}}
                            for side, (i, n), p in zip(("away", "home"), (away, home), points)]}]}]

    def scoreboard(self, code, day):
        return self.events

@pytest.fixture()
def secrets(monkeypatch):
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", URL)
    monkeypatch.setenv("DISCORD_RECORD_WEBHOOK_URL", URL)

def _fields(e):
    return {f["name"]: f["value"] for f in e["fields"]}

def test_each_new_pick_goes_once(conn, secrets):
    _pick(conn, "a")
    http = FakeHttp()
    assert reflex.run(conn, http=http) == {"sent": 1, "graded": 0, "settled posted": 0}
    (body,) = http.posts
    assert body["content"] == "Reflex pick: Blue Jackets to win at +116, $200, grade A"
    f = _fields(body["embeds"][0])
    assert f["Odds"] == "+116 at Caesars" and f["Stake"] == "$200 (2 units)" and f["To win"] == "$232.00"
    assert f["Win chance by the odds"] == "45.6%" and f["Big bets on this side"] == "91% (8-2)"
    _pick(conn, "b", "Over", "totals", 233.5, -107, 100, "B")
    _pick(conn, "c", "Canadiens", "spreads", -1.5, -120, 50, "C")
    assert reflex.run(conn, http=http)["sent"] == 2 and reflex.run(conn, http=http)["sent"] == 0
    assert http.posts[1]["content"] == "2 new Reflex picks" and len(http.posts) == 2
    assert [e["title"] for e in http.posts[1]["embeds"]] == ["Reflex pick: Over 233.5", "Reflex pick: Canadiens −1.5"]
    assert _fields(http.posts[1]["embeds"][0])["Stake"] == "$100 (1 unit)"
    assert _fields(http.posts[1]["embeds"][1])["Stake"] == "$50 (0.5 units)"

def test_a_failed_send_is_tried_again_and_hides_the_address(conn, secrets, caplog):
    _pick(conn, "a")
    assert reflex.run(conn, http=FakeHttp(500))["sent"] == "failed"
    assert "secret" not in caplog.text
    assert reflex.run(conn, http=FakeHttp())["sent"] == 1

def test_no_secret_sends_nothing(conn, monkeypatch):
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("DISCORD_RECORD_WEBHOOK_URL", raising=False)
    _pick(conn, "a")
    http = FakeHttp()
    assert reflex.run(conn, http=http) == {"sent": 0, "graded": 0, "settled posted": 0} and not http.posts
    assert conn.execute("SELECT sent_at FROM reflex_picks").fetchone()["sent_at"] is None

def test_results_are_graded_and_posted_once(conn, secrets):
    _pick(conn, "won", hours=-5)
    _pick(conn, "lost", "Under", "totals", 4.5, -110, 100, "B", hours=-5)
    _pick(conn, "push", "Canadiens", "spreads", 1.0, -110, 50, "C", hours=-5)
    _pick(conn, "later")
    http = FakeHttp()
    assert reflex.run(conn, Board(), http) == {"sent": 1, "graded": 3, "settled posted": 3}
    body = http.posts[-1]
    assert body["content"] == "Reflex record: 1–1–1, +1.32u (+$132.00)"
    assert body["embeds"][0]["title"] == "3 Reflex picks settled: +$132.00"
    assert "**Won +$232.00**: Blue Jackets to win at +116, $200, grade A (NHL, Columbus Blue Jackets 3, Montreal " \
           "Canadiens 2)" in body["embeds"][0]["description"]
    f = _fields(body["embeds"][1])
    assert f["Bankroll"] == "$10,132.00" and f["Win rate"] == "50.0%" and f["ROI"] == "+37.7%"      # 132 / 350
    assert f["Same picks at a flat $100"] == "+$16.00" and f["Open picks"] == "1, $200"
    assert f["By grade"] == "A: 1–0, +2.32u\nB: 0–1, −1.00u\nC: 0–0–1, 0.00u"
    assert reflex.run(conn, Board(), http)["settled posted"] == 0 and len(http.posts) == 2
    assert discord_record.stats([dict(r) for r in conn.execute(discord_record.BETS_SQL)], 10_000)["settled"] == 0

@pytest.mark.parametrize("name, completed", [("STATUS_IN_PROGRESS", False), ("STATUS_POSTPONED", False),
                                             ("STATUS_CANCELED", True)])
def test_a_game_that_is_not_final_waits(conn, secrets, name, completed):
    _pick(conn, "a", hours=-5)
    assert reflex.grade(conn, Board(points=(0, 0), name=name, completed=completed)) == 0

@pytest.mark.parametrize("side, kind, line, points, result", [
    ("Blue Jackets", "moneyline", None, (3, 2), "won"), ("Canadiens", "moneyline", None, (3, 2), "lost"),
    ("Canadiens", "spreads", -9.5, (10, 20), "won"), ("Canadiens", "spreads", -9.5, (11, 20), "lost"),
    ("Blue Jackets", "spreads", 9.5, (11, 20), "won"), ("Blue Jackets", "spreads", 10, (10, 20), "push"),
    ("Over", "totals", 5.5, (3, 3), "won"), ("Over", "totals", 5.5, (3, 2), "lost"),
    ("Under", "totals", 5.5, (3, 2), "won"), ("Under", "totals", 5, (3, 2), "push")])
def test_settle(side, kind, line, points, result):
    r = {"sport": "nhl", "away": "Blue Jackets", "home": "Canadiens", "side": side, "market_type": kind, "line": line,
         "game_start": datetime.now(timezone.utc) - timedelta(hours=5)}
    assert reflex.settle(r, reflex.final(Board(points=points), r)) == result

def test_the_longest_message_stays_within_discords_limits(conn, secrets):
    for i in range(reflex.PER_MESSAGE):
        _pick(conn, f"p{i}", "_" * 999, away="_" * 999, home="_" * 999)
    conn.execute("UPDATE reflex_picks SET book = repeat('_', 999), big_bets = repeat('_', 999), resting = repeat('_', 999)")
    conn.commit()
    http = FakeHttp()
    assert reflex.run(conn, http=http)["sent"] == reflex.PER_MESSAGE
    (body,) = http.posts
    size = sum(len(e["title"]) + len(e["description"]) + len(e["footer"]["text"])
               + sum(len(f["name"]) + len(f["value"]) for f in e["fields"]) for e in body["embeds"])
    assert size <= 6000 and len(body["embeds"]) <= 10
