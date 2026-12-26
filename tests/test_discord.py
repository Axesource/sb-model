"""Discord messages for new bets (sbmodel/discord.py): each bet once, a failed send tried again, nothing without the
secret, and never the webhook's address in a log or an error."""
import logging
from pathlib import Path

import httpx
import pytest

from sbmodel import discord

URL = "https://discord.com/api/webhooks/123456/abc-DEF_secret"
ALERTS = Path(discord.__file__).with_name("alerts.sql")


class FakeHttp:
    def __init__(self, *answers):
        self.posts, self.answers = [], list(answers)

    def post(self, url, json=None, headers=None, timeout=None):
        self.posts.append(json)
        a = self.answers.pop(0) if self.answers else 204
        if isinstance(a, Exception):
            raise a
        return httpx.Response(a, json={"retry_after": 0.5}) if a == 429 else httpx.Response(a)


def _bet(conn, token, verdict="BET", hours=5, check="passed", outcome="Under", kind="totals", line=223.5,
         question="Thunder vs. Timberwolves: O/U 223.5", decided="0 hours"):
    conn.execute(
        """INSERT INTO rule_picks (token_id, condition_id, decided_at, game_start, sport, event_title, question,
                                   market_type, line, outcome, verdict, check_code, decided_by, bettor, bettor_bets,
                                   bettor_avg_clv, bettor_price, my_price, fair_price, edge, stake, confidence, against)
           VALUES (%s, %s, now() - %s::interval, now() + make_interval(hours => %s), 'nba', 'Thunder vs. Timberwolves',
                   %s, %s, %s, %s, %s, %s, 'why', 'just_wins', 79, 0.02517, 0.52, 0.49, 0.528, 0.0776, %s, 77.5,
                   'carelia (fade)')""",
        (token, "c" + token, decided, hours, question, kind, line, outcome, verdict, check,
         186 if verdict == "BET" else 0))
    conn.commit()


def test_each_new_bet_goes_once(conn):
    _bet(conn, "a")
    _bet(conn, "skip", "SKIP")
    _bet(conn, "cancelled", check="cancelled")
    _bet(conn, "old", hours=-3, decided="9 hours")
    http = FakeHttp()
    assert discord.send_new_bets(conn, URL, http) == {"sent": 1}
    (body,) = http.posts
    assert body["content"] == "New bet: Under 223.5 at 49¢, $186"
    assert body["allowed_mentions"] == {"parse": []}
    (e,) = body["embeds"]
    f = {x["name"]: x["value"] for x in e["fields"]}
    assert f["Limit buy at"] == "49¢" and f["Stake"] == "$186 (1.86 units)" and f["Confidence"] == "78/100"
    assert f["Bettor's price"] == "52¢" and f["Fair price"] == "52.8¢" and f["Edge"] == "7.8%"
    assert f["Bettor"] == "just\\_wins: 79 NBA total bets, CLV +2.5%" and f["Against"] == "carelia (fade)"
    assert discord.send_new_bets(conn, URL, http) == {"sent": 0} and len(http.posts) == 1
    # A skip that becomes a bet is sent then. The project's own alerts aren't touched.
    conn.execute("UPDATE rule_picks SET verdict = 'BET', stake = 50 WHERE token_id = 'skip'")
    conn.commit()
    assert discord.send_new_bets(conn, URL, http) == {"sent": 1}


@pytest.mark.parametrize("answer", [500, 404, httpx.ConnectError("no route to " + URL)])
def test_a_failed_send_is_tried_again_and_hides_the_address(conn, caplog, answer):
    _bet(conn, "a")
    out = discord.send_new_bets(conn, URL, FakeHttp(answer))
    assert out["sent"] == 0 and out["unsent"] == 1
    assert "secret" not in out["error"] and "secret" not in caplog.text
    assert discord.send_new_bets(conn, URL, FakeHttp()) == {"sent": 1}


def test_many_bets_are_split_and_only_the_unsent_ones_go_again(conn):
    for i in range(7):
        _bet(conn, f"t{i}")
    out = discord.send_new_bets(conn, URL, FakeHttp(204, 500))
    assert (out["sent"], out["unsent"]) == (4, 3)
    http = FakeHttp()
    assert discord.send_new_bets(conn, URL, http) == {"sent": 3}
    assert http.posts[0]["content"] == "3 new bets" and len(http.posts[0]["embeds"]) == 3


def test_a_sent_bet_that_is_cancelled_gets_one_more_message(conn):
    _bet(conn, "a")
    _bet(conn, "before", decided="5 hours")      # logged before the switch-on: neither message is sent
    assert discord.send_new_bets(conn, URL, FakeHttp()) == {"sent": 1}
    conn.execute("""UPDATE rule_picks SET check_code = 'cancelled', filled = false, decided_by = decided_by ||
                    '; buy cancelled Dec 25, 2:22 PM, not filled, injury news since it went in: A Player out (Magic)'""")
    conn.commit()
    assert discord.send_new_bets(conn, URL, FakeHttp(500))["error"] == "Discord answered 500"
    http = FakeHttp()
    assert discord.send_new_bets(conn, URL, http) == {"sent": 0, "cancelled": 1}
    assert http.posts[0]["content"] == "Cancelled: Under 223.5 at 49¢, $186"
    assert "A Player out (Magic)" in http.posts[0]["embeds"][0]["description"]
    assert discord.send_new_bets(conn, URL, http) == {"sent": 0} and len(http.posts) == 1


def test_a_missing_table_is_made(conn):
    conn.execute("DROP TABLE discord_alerts")
    conn.commit()
    _bet(conn, "a")
    assert discord.send_new_bets(conn, URL, FakeHttp()) == {"sent": 1}


def test_the_longest_message_stays_within_discords_limits(conn):
    for i in range(discord.PER_MESSAGE):
        _bet(conn, f"t{i}")
    conn.execute("UPDATE rule_picks SET outcome = repeat('o', 999), event_title = repeat('_', 999), "
                 "bettor = repeat('_', 999), against = repeat('_', 999)")
    conn.commit()
    http = FakeHttp()
    discord.send_new_bets(conn, URL, http)
    (body,) = http.posts
    size = sum(len(e["title"]) + len(e["description"]) + len(e["footer"]["text"])
               + sum(len(f["name"]) + len(f["value"]) for f in e["fields"]) for e in body["embeds"])
    assert size <= 6000 and len(body["content"]) <= 2000


def test_names_match_the_project_alerts(conn):
    conn.execute(ALERTS.read_text())
    conn.commit()
    for i, (kind, outcome, line, question) in enumerate([
            ("totals", "Under", 223.5, "A vs. B: O/U 223.5"), ("totals", "Over", 45.0, "A vs. B: O/U 45"),
            ("spreads", "Nuggets", -3.5, "Spread: Nuggets (-3.5)"),
            ("spreads", "Warriors", -3.5, "Spread: Nuggets (-3.5)"),
            ("moneyline", "No", None, "Will Kawkab AC vs. Fath Union Sport end in a draw?"),
            ("moneyline", "Yes", None, "Will Kawkab AC win on 2026-12-25?"),
            ("moneyline", "CyberHero", None, "Dota 2: Froglings vs CyberHero"),
            ("both_teams_to_score", "Yes", None, "A vs. B: Both Teams to Score")]):
        _bet(conn, f"t{i}", kind=kind, outcome=outcome, line=line, question=question)
    mine = {r["token_id"]: discord.bet_name(r) for r in conn.execute("SELECT * FROM rule_picks")}
    theirs = {r["token_id"]: r["line"].split("**")[1] for r in conn.execute("SELECT * FROM claim_rule_alerts()")}
    assert mine == theirs and len(mine) == 8


def test_no_secret_sends_nothing(monkeypatch):
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)
    assert discord.send_new_bets(None)["sent"] == 0      # the database isn't even read
    assert "nothing sent" in discord.send_test()


def test_waits_when_discord_asks_and_refuses_other_addresses():
    waits, http = [], FakeHttp(429, 204)
    discord.post(URL, {"content": "x"}, http, waits.append)
    assert waits == [0.5] and len(http.posts) == 2
    for bad in ("https://example.com/api/webhooks/1/secret", URL + "@evil.com", "secret"):
        with pytest.raises(RuntimeError) as e:
            discord.post(bad, {}, http)
        assert "secret" not in str(e.value)


def test_httpx_does_not_log_the_address(caplog):
    caplog.set_level(logging.INFO)
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(204))) as http:
        discord.post(URL, {"content": "x"}, http)
        http.get("https://example.com/other")
    assert "secret" not in caplog.text and "example.com/other" in caplog.text


def test_the_last_bet_can_be_sent_again(conn):
    _bet(conn, "older", decided="4 hours", outcome="Over")
    _bet(conn, "last", check="cancelled")
    http = FakeHttp()
    discord.send_last(conn, URL, http)
    (body,) = http.posts
    assert body["content"] == "Last bet placed, since CANCELLED: Under 223.5 at 49¢, $186"
    assert body["embeds"][0]["fields"][0]["value"].startswith("Cancelled before it filled")
    assert conn.execute("SELECT count(*) AS n FROM discord_alerts").fetchone()["n"] == 0
