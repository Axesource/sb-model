"""Reflex picks on Discord (sbmodel/reflex.py): each pick, removal and result once, a failed send tried again, graded by the
final score, and the rules' record left alone. The forecast's check is off here; it has tests of its own, with the closing prices
(test_reflex_prices.py)."""
from datetime import datetime, timedelta, timezone

import pytest

from sbmodel import discord_record, reflex, reflex_prices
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

@pytest.fixture(autouse=True)
def unchecked(monkeypatch):
    monkeypatch.setattr(reflex_prices, "settings", lambda conn: {**reflex_prices.DEFAULTS, "reflex_forecast": 0})

def _did(**n):
    """What a run returns when it did only this."""
    return {"checked": {}, "sent": 0, "removed": 0, "graded": 0, "closed": 0, "settled posted": 0,
            **{k.replace("_", " "): v for k, v in n.items()}}

@pytest.fixture()
def secrets(monkeypatch):
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", URL)
    monkeypatch.setenv("DISCORD_RECORD_WEBHOOK_URL", URL)
    monkeypatch.setattr(reflex, "DAILY_HOUR", 24)      # no daily record, whatever the hour the tests run at

def test_each_new_pick_goes_once(conn, secrets):
    _pick(conn, "a")
    http = FakeHttp()
    assert reflex.run(conn, http=http) == _did(sent=1)
    (body,) = http.posts
    assert body["content"].startswith("Reflex pick: Blue Jackets to win at +116, $200, grade A\n[Open the dashboard](<https://")
    (e,) = body["embeds"]
    assert e["title"] == "🏒 Blue Jackets to win  +116" and e["color"] == reflex.GOLD
    assert "**Grade A** · **$200** to win **$232.00** · Caesars\n" in e["description"]
    assert e["description"].endswith("```\nBig bets █████████░ 91% 8–2\nResting  ██████░░░░ 57%\n```")
    assert e["footer"]["text"] == "Odds give it 45.6%, it needs 46.3%. Paper bet, price locked"
    _pick(conn, "b", "Over", "totals", 233.5, -107, 100, "B")
    _pick(conn, "c", "Canadiens", "spreads", -1.5, -120, 50, "C")
    conn.execute("UPDATE reflex_picks SET books_toward = 14, books_total = 15, line_pts = 2.9, line_note = 'Holding' WHERE id = 'b'")
    conn.commit()
    assert reflex.run(conn, http=http)["sent"] == 2 and reflex.run(conn, http=http)["sent"] == 0
    assert http.posts[1]["content"].startswith("2 new Reflex picks, $150 at risk\n") and len(http.posts) == 2
    over, spread = http.posts[1]["embeds"]
    assert over["title"] == "🏒 Over 233.5  −107" and over["color"] == reflex.BLUE
    assert over["description"].endswith("Books    █████████░ 14/15 +2.9\n```*Holding*")
    assert spread["title"] == "🏒 Canadiens −1.5  −120" and "Books" not in spread["description"]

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
    assert reflex.run(conn, http=http) == _did() and not http.posts
    assert conn.execute("SELECT sent_at FROM reflex_picks").fetchone()["sent_at"] is None

def test_results_are_graded_and_posted_once(conn, secrets):
    _pick(conn, "won", hours=-5)
    _pick(conn, "lost", "Under", "totals", 4.5, -110, 100, "B", hours=-5)
    _pick(conn, "push", "Canadiens", "spreads", 1.0, -110, 50, "C", hours=-5)
    _pick(conn, "later")
    http = FakeHttp()
    assert reflex.run(conn, Board(), http) == _did(sent=1, graded=3, settled_posted=3)
    body = http.posts[-1]
    assert body["content"] == "Reflex: 3 settled, +$132.00 · record 1–1–1, +1.32u"
    first, record = body["embeds"]
    assert first["title"] == "+$132.00 from 3 picks" and first["color"] == reflex.GREEN
    assert "✅ **Blue Jackets to win** +116 · **+$232.00**\nGrade A · Columbus Blue Jackets 3, Montreal Canadiens 2" \
        in first["description"]
    assert record["title"] == "Reflex record 1–1–1"
    for line in ("Profit    +$132.00 (+1.32u)", "Bankroll  $10,132.00", "ROI       +37.7%", "Win rate  50%",      # 132 / 350
                 "Flat $100 +$16.00", "Grade A   1–0     +2.32u", "Grade B   0–1     −1.00u", "Grade C   0–0–1   0.00u"):
        assert line in record["description"]
    assert "```Next check for results: <t:" in record["description"]
    assert record["footer"]["text"].startswith("1 open, $200 at risk.")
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
        _pick(conn, f"p{i}", "_" * 999, stake=12345, away="_" * 999, home="_" * 999)
    conn.execute("UPDATE reflex_picks SET book = repeat('_', 999), big_bets = '100% (99-99)', resting = '100%', books_toward = 16, "
                 "books_total = 16, line_pts = -10.4, line_note = repeat('_', 999), forecast_cents = -10.04, checked_at = now()")
    conn.commit()
    http = FakeHttp()
    assert reflex.run(conn, http=http)["sent"] == reflex.PER_MESSAGE
    (body,) = http.posts
    size = sum(len(e["title"]) + len(e["description"]) + len(e["footer"]["text"]) for e in body["embeds"])
    assert size <= 6000 and len(body["embeds"]) <= 10

def test_the_open_picks_can_be_sent_again(conn, secrets):
    _pick(conn, "open")
    _pick(conn, "done", hours=-5)
    http = FakeHttp()
    assert reflex.run(conn, Board(), http) == _did(sent=1, graded=1, settled_posted=1)
    assert reflex.run(conn, Board(), http, again=True) == _did(sent=1)
    assert len(http.posts) == 3 and reflex.run(conn, Board(), http)["sent"] == 0

def test_the_record_goes_out_once_a_day(conn, secrets, monkeypatch):
    monkeypatch.setattr(reflex, "DAILY_HOUR", 9)
    early, late = (datetime(2026, 12, 30, hour, 55, tzinfo=timezone.utc) for hour in (12, 14))      # 7:55 and 9:55 AM Toronto
    http = FakeHttp()
    assert reflex.send_results(conn, URL, http, now=late) == 0 and not http.posts                   # no picks yet
    _pick(conn, "won", hours=-5)
    _pick(conn, "later")
    conn.execute("UPDATE reflex_picks SET sent_at = now()")
    assert reflex.grade(conn, Board()) == 1
    assert reflex.send_results(conn, URL, http, now=early) == 1 and reflex.send_results(conn, URL, http, now=early) == 0
    assert [p["content"].split(":")[0] for p in http.posts] == ["Reflex"]
    with pytest.raises(RuntimeError):
        reflex.send_results(conn, URL, FakeHttp(500), now=late)
    conn.rollback()
    assert reflex.send_results(conn, URL, http, now=late) == 0 and reflex.send_results(conn, URL, http, now=late) == 0
    assert len(http.posts) == 2
    assert http.posts[1]["content"] == "Reflex daily record: 1–0, +2.32u · 1 open, $200 at risk"
    (record,) = http.posts[1]["embeds"]
    assert record["title"] == "Daily Reflex record 1–0"
    next_check = int(datetime(2026, 12, 30, 17, 50, tzinfo=timezone.utc).timestamp())               # 12:50 PM Toronto
    assert f"Next check for results: <t:{next_check}:t>." in record["description"]
    assert conn.execute("SELECT key FROM discord_record").fetchall() == [{"key": "reflex-daily:2026-12-30"}]

def _remove(conn, id, why="Big bets on our side fell to 71% (a pick needs 80%)"):
    conn.execute("UPDATE reflex_picks SET removed_at = now(), removed_note = %s WHERE id = %s", (why, id))
    conn.commit()

def test_a_pick_taken_back_is_announced_once_and_leaves_the_records_totals(conn, secrets):
    _pick(conn, "gone")
    _pick(conn, "stays", "Over", "totals", 5.5, -110, 100, "B")
    http = FakeHttp()
    assert reflex.run(conn, http=http)["sent"] == 2
    _remove(conn, "gone")
    assert reflex.run(conn, http=http) == _did(removed=1)
    body = http.posts[-1]
    assert body["content"].startswith("🚫 Reflex pick removed: Blue Jackets to win. Big bets on our side fell to 71% (a pick needs 80%)\n")
    (e,) = body["embeds"]
    assert e["title"] == "🚫 Removed: Blue Jackets to win  +116" and e["color"] == reflex.RED
    assert e["description"].endswith("**Why:** Big bets on our side fell to 71% (a pick needs 80%)")
    assert reflex.run(conn, http=http)["removed"] == 0 and len(http.posts) == 2
    conn.execute("UPDATE reflex_picks SET game_start = game_start - interval '10 hours'")
    conn.commit()
    assert reflex.run(conn, Board(), http) == _did(graded=2, settled_posted=1)      # the result of the other one is posted
    assert http.posts[-1]["content"] == "Reflex: ❌ Over 5.5 −$100.00 · record 0–1, −1.00u"       # 3-2 is under 5.5
    record = http.posts[-1]["embeds"][-1]
    assert "No open picks" in record["footer"]["text"] and "Bankroll  $9,900.00\n" in record["description"]
    assert "\n\nNot counted\nRemoved   1–0     +2.32u\n```" in record["description"]
    assert reflex.run(conn, http=http, again=True)["sent"] == 0

def test_a_removed_picks_result_alone_posts_nothing(conn, secrets):
    _pick(conn, "gone")
    http = FakeHttp()
    assert reflex.run(conn, http=http)["sent"] == 1
    _remove(conn, "gone")
    assert reflex.run(conn, http=http)["removed"] == 1
    conn.execute("UPDATE reflex_picks SET game_start = game_start - interval '10 hours'")
    conn.commit()
    assert reflex.run(conn, Board(), http) == _did(graded=1) and len(http.posts) == 2
    assert reflex.run(conn, Board(), http) == _did()

def test_a_pick_taken_back_before_it_was_sent_is_never_mentioned(conn, secrets):
    _pick(conn, "a")
    _remove(conn, "a")
    http = FakeHttp()
    assert reflex.run(conn, http=http) == _did() and not http.posts

def test_a_removal_that_missed_the_start_leaves_the_pick_standing(conn, secrets):
    _pick(conn, "a")
    http = FakeHttp()
    assert reflex.run(conn, http=http)["sent"] == 1
    _remove(conn, "a")
    conn.execute("UPDATE reflex_picks SET game_start = now() - interval '5 hours'")
    conn.commit()
    assert reflex.run(conn, Board(), http) == _did(graded=1, settled_posted=1)
    assert "Not counted" not in http.posts[-1]["embeds"][-1]["description"]

def test_a_failed_removal_is_tried_again(conn, secrets):
    _pick(conn, "a")
    assert reflex.run(conn, http=FakeHttp())["sent"] == 1
    _remove(conn, "a", None)
    assert reflex.run(conn, http=FakeHttp(500))["removed"] == "failed"
    http = FakeHttp()
    assert reflex.run(conn, http=http)["removed"] == 1
    assert http.posts[0]["content"].startswith("🚫 Reflex pick removed: Blue Jackets to win. It no longer passes the scan\n")

def test_picks_taken_back_together_share_a_message_within_discords_limits(conn, secrets):
    for i in range(reflex.PER_MESSAGE):
        _pick(conn, f"p{i}", "_" * 999, away="_" * 999, home="_" * 999)
    http = FakeHttp()
    assert reflex.run(conn, http=http)["sent"] == reflex.PER_MESSAGE
    for i in range(reflex.PER_MESSAGE):
        _remove(conn, f"p{i}", "_" * 999)
    assert reflex.run(conn, http=http)["removed"] == reflex.PER_MESSAGE and len(http.posts) == 2
    body = http.posts[1]
    assert body["content"].startswith(f"🚫 {reflex.PER_MESSAGE} Reflex picks removed\n[Open the dashboard](<https://")
    size = sum(len(e["title"]) + len(e["description"]) + len(e["footer"]["text"]) for e in body["embeds"])
    assert size <= 6000 and len(body["embeds"]) == reflex.PER_MESSAGE
