"""What Polymarket's prices say of the Reflex picks (sbmodel/reflex_prices.py): the market a pick is on, the forecast's check before
it is sent, the closing price, and what the record shows of both."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from test_discord import FakeHttp
from test_forecast import NOW, SHARP, World, clock, model, quoted  # noqa: F401  (clock applies to every test here)
from test_reflex import _did, _pick, secrets  # noqa: F401

from sbmodel import catalogue, forecast, reflex, reflex_prices
from sbmodel.espn import Espn

PRM = reflex_prices.DEFAULTS


class Schedule(Espn):
    """ESPN with these games: (visitors, home team, hours to the start, points), a team by its place and its name."""

    def __init__(self, *games):
        super().__init__(http=object())
        self.events = []
        for n, (away, home, hours, *points) in enumerate(games):
            start = datetime.fromtimestamp(NOW + hours * 3600, timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
            self.events.append({"id": str(n), "date": start, "competitions": [{
                "date": start, "status": {"type": {"name": "STATUS_FINAL", "completed": True}} if points else {},
                "competitors": [{"homeAway": where, "score": str(p), "team": {
                    "id": f"{n}{where}", "displayName": " ".join(team), "location": team[0], "name": team[1]}}
                    for where, team, p in zip(("away", "home"), (away, home), points[0] if points else (0, 0))]}]})

    def scoreboard(self, code, day):
        return self.events


NETS, BLAZERS = ("Brooklyn", "Nets"), ("Portland", "Trail Blazers")
ESPN = Schedule((NETS, BLAZERS, 10))


def pick(conn, id="a", side="Nets", kind="spreads", line=-4.5, hours=10, **kw):
    """A pick on the game that World has: the Nets at the Trail Blazers."""
    _pick(conn, id, side, kind, line, **{"odds": -110, "stake": 100, "hours": hours, "away": "Nets", "home": "Trail Blazers", "sport": "nba", **kw})


def row(conn, id="a"):
    r = conn.execute("SELECT * FROM reflex_picks WHERE id = %s", (id,)).fetchone()
    conn.commit()
    return r


@pytest.fixture()
def scan(tmp_path):
    """This run's forecast, made from a World: up 2 cents where the sharp bettor is, and down 2 where they aren't. It keeps count of
    how often it was asked."""
    def make(world):
        out = SimpleNamespace(asked=0)
        def get():
            out.asked += 1
            return forecast.work_out(world, model(tmp_path))
        out.get = get
        return out
    return make


def backing(*sides, cond="m1", **kw):
    """A World with one market, on which the sharp bettor has bought the sides named ("A": the first outcome, "B": the second)."""
    w = quoted(World().market(cond, **kw), cond)
    for side in sides:
        w.trade(3, cond, .51, 800, side=side, who=SHARP)
    return w


# ---- a pick's market ------------------------------------------------------------------------------------------------------------

def market(title, kind, outcomes, line=None, sport="nba", hours=10.0, ev=None):
    return {"cond": f"{title} {line}", "ev": ev or title, "title": title, "sport": sport, "mt": kind, "line": line, "o0": outcomes[0],
            "o1": outcomes[1], "gs": int(NOW + hours * 3600), "tokens": ["A", "B"]}


def a_pick(sport, away, home, kind, side, line=None, hours=10.0):
    return {"id": "a", "sport": sport, "away": away, "home": home, "market_type": kind, "side": side, "line": line,
            "game_start": datetime.fromtimestamp(NOW + hours * 3600 + 600, timezone.utc)}


@pytest.mark.parametrize("r, game, markets, side, line", [
    (a_pick("nba", "Bulls", "Hawks", "totals", "Over", 233.5), (("Chicago", "Bulls"), ("Atlanta", "Hawks")),
     [market("Bulls vs. Hawks", "totals", ("Over", "Under"), n) for n in (231.5, 233.5, 234.5)], 0, 233.5),
    (a_pick("nba", "Clippers", "Pacers", "totals", "Under", 220.5), (("LA", "Clippers"), ("Indiana", "Pacers")),
     [market("Clippers vs. Pacers", "totals", ("Over", "Under"), n) for n in (221.5, 220.5)], 1, 220.5),
    (a_pick("nba", "Spurs", "Wizards", "spreads", "Wizards", 11.5), (("San Antonio", "Spurs"), ("Washington", "Wizards")),
     [market("Spurs vs. Wizards", "spreads", ("Spurs", "Wizards"), n) for n in (-12.5, -11.5, -10.5)], 1, 11.5),
    (a_pick("nfl", "Ravens", "Bengals", "spreads", "Bengals", -9.5), (("Baltimore", "Ravens"), ("Cincinnati", "Bengals")),
     [market("Ravens vs. Bengals", "spreads", o, n, "nfl") for o, n in ((("Ravens", "Bengals"), -9.5), (("Bengals", "Ravens"), -8.5))], 0, -8.5),
    (a_pick("cbb", "Drexel", "William & Mary", "spreads", "William & Mary", -9.5), (("Drexel", "Dragons"), ("William & Mary", "Tribe")),
     [market("Drexel Dragons vs. William & Mary Tribe", "spreads", ("William & Mary Tribe", "Drexel Dragons"), -9.5, "cbb")], 0, -9.5),
    # Polymarket's own names for a team
    (a_pick("nhl", "Devils", "Mammoth", "moneyline", "Mammoth"), (("New Jersey", "Devils"), ("Utah", "Mammoth")),
     [market("New Jersey Devils vs. Utah", "moneyline", ("New Jersey Devils", "Utah"), sport="nhl")], 1, None),
    (a_pick("cbb", "UConn", "Providence", "moneyline", "UConn"), (("UConn", "Huskies"), ("Providence", "Friars")),
     [market("Connecticut Huskies vs. Providence Friars", "moneyline", ("Connecticut Huskies", "Providence Friars"), sport="cbb")], 0, None),
    (a_pick("cfb", "Miami", "Ole Miss", "moneyline", "Ole Miss"), (("Miami", "Hurricanes"), ("Ole Miss", "Rebels")),
     [market("Miami (FL) vs. Ole Miss", "moneyline", ("Miami (FL)", "Ole Miss"), sport="cfb")], 1, None),
])
def test_a_picks_side_is_found_by_its_teams_and_the_nearest_line(r, game, markets, side, line):
    best = reflex_prices.sides(r, reflex_prices.names(Schedule((*game, 10)), r), markets)[0]
    assert (best["side"], best["line"]) == (side, line)


def test_without_espn_the_picks_own_names_do_where_polymarket_uses_them():
    spread = a_pick("cbb", "Niagara", "Sacred Heart", "spreads", "Sacred Heart", -6.5)
    there = [market("Niagara Purple Eagles vs. Sacred Heart Pioneers", "spreads", ("Sacred Heart Pioneers", "Niagara Purple Eagles"), -6.5, "cbb")]
    assert reflex_prices.sides(spread, reflex_prices.names(Schedule(), spread), there)[0]["side"] == 0
    devils = a_pick("nhl", "Devils", "Mammoth", "moneyline", "Mammoth")
    there = [market("New Jersey Devils vs. Utah", "moneyline", ("New Jersey Devils", "Utah"), sport="nhl")]
    assert reflex_prices.sides(devils, reflex_prices.names(Schedule(), devils), there) == []


def test_another_game_or_a_line_far_off_is_not_the_picks():
    r = a_pick("cfb", "Texas", "Oklahoma", "spreads", "Texas", -3)
    ours = reflex_prices.names(Schedule((("Texas", "Longhorns"), ("Oklahoma", "Sooners"), 10)), r)
    found = lambda *ms: [(s["at"], s["line"]) for s in reflex_prices.sides(r, ours, list(ms))]  # noqa: E731
    def spread(title="Texas vs. Oklahoma", outcomes=("Texas", "Oklahoma"), line=-3.5, **kw):
        return market(title, "spreads", outcomes, line, **{"sport": "cfb", **kw})
    right = spread()
    assert found(right) == [(0, -3.5)]
    assert found(spread("Texas Tech Red Raiders vs. Oklahoma State Cowboys", ("Texas Tech Red Raiders", "Oklahoma State Cowboys"))) == []
    assert found(spread(hours=24 * 7), spread(sport="cbb"), spread(line=-5.5), spread(line=None), spread("Texas vs. Houston", ("Texas", "Houston"))) == []
    assert found(spread(line=-4.5), spread(line=-2.5), right) == [(1, -2.5), (2, -3.5), (0, -4.5)]
    # Two games of the same teams in one day: the one that starts nearer to ours.
    assert found(spread(hours=8.5, ev="early"), spread(hours=10.5, ev="late")) == [(1, -3.5)]


# ---- the check ------------------------------------------------------------------------------------------------------------------

def test_a_backed_pick_is_sent_with_the_forecast_on_its_card(conn, secrets, scan):  # noqa: F811
    pick(conn)
    http, now = FakeHttp(), scan(backing("A"))
    assert reflex.run(conn, ESPN, http, client=World(), scan=now) == _did(checked={"backed": 1}, sent=1)
    (e,) = http.posts[0]["embeds"]
    assert e["description"].endswith("Resting  ██████░░░░ 57%\nForecast +2.0c by the start\n```")
    r = row(conn)
    assert (r["forecast_cents"], r["pm_condition"], r["pm_token"], r["pm_line"]) == (2.0, "m1", "m1A", -4.5)
    assert r["checked_at"] and r["skipped_at"] is None and r["removed_at"] is None and r["removed_note"] is None
    assert reflex.run(conn, ESPN, http, client=World(), scan=now) == _did() and now.asked == 1      # nothing left to ask it about


def test_a_pick_the_forecast_does_not_back_is_skipped_and_never_sent(conn, secrets, scan):  # noqa: F811
    pick(conn)
    http, now = FakeHttp(), scan(backing("B"))
    assert reflex.run(conn, ESPN, http, client=World(), scan=now) == _did(checked={"skipped": 1}) and not http.posts
    r = row(conn)
    assert r["skipped_at"] and r["removed_at"] and r["sent_at"] is None and r["forecast_cents"] == -2.0
    assert r["removed_note"] == "Skipped: our forecast has the price moving -2.00c by the start, a pick needs +0.5c"
    assert reflex.run(conn, ESPN, http, client=World(), scan=now) == _did() and now.asked == 1


@pytest.mark.parametrize("cents, backed", [(0.5, True), (0.49, False), (0.0, False)])
def test_it_takes_half_a_cent(conn, tmp_path, cents, backed):
    w = backing("A")
    calls = forecast.work_out(w, model(tmp_path, up=cents))
    r = a_pick("nba", "Nets", "Trail Blazers", "spreads", "Nets", -4.5)
    assert (reflex_prices.ask(r, reflex_prices.names(ESPN, r), calls, PRM)["why"] is None) is backed


@pytest.mark.parametrize("world, why", [
    (World().market("m1", line=-9.5), "no forecast: Polymarket has no traded market on this game within 2 points of this line"),
    (quoted(World().market("m1"), "m1", shares=100), "no forecast: $100 bet on this market so far, needs $300"),
    (quoted(World().market("m1"), "m1", minutes_ago=55), "no forecast: the game last traded 55 minutes ago")])
def test_a_pick_without_a_forecast_is_skipped(conn, secrets, scan, world, why):  # noqa: F811
    pick(conn)
    assert reflex.run(conn, ESPN, FakeHttp(), client=World(), scan=scan(world))["checked"] == {"skipped": 1}
    assert row(conn)["removed_note"] == f"Skipped: {why}"


def test_the_next_line_speaks_for_one_without_a_call_but_the_price_kept_is_our_lines(conn, secrets, scan):  # noqa: F811
    w = quoted(backing("A", cond="next", line=-5.5).market("ours"), "ours", shares=50)
    pick(conn)
    assert reflex.run(conn, ESPN, FakeHttp(), client=World(), scan=scan(w))["checked"] == {"backed": 1}
    assert (row(conn)["forecast_cents"], row(conn)["pm_token"], row(conn)["pm_line"]) == (2.0, "oursA", -4.5)


def test_a_pick_waits_until_the_forecast_reaches_its_game(conn, secrets, scan):  # noqa: F811
    pick(conn, hours=60)
    http, now = FakeHttp(), scan(backing("A"))
    assert reflex.run(conn, ESPN, http, client=World(), scan=now) == _did(checked={"waiting": 1}) and now.asked == 0
    rows = [dict(r) for r in conn.execute(reflex.ALL_SQL)]
    assert reflex.message(rows, set())["embeds"][0]["footer"]["text"].startswith("No open picks, 1 waiting for the forecast. ")
    conn.execute("UPDATE reflex_picks SET game_start = game_start - interval '50 hours'")
    conn.commit()
    assert reflex.run(conn, ESPN, http, client=World(), scan=now) == _did(checked={"backed": 1}, sent=1)


def test_picks_wait_while_the_forecast_fails_and_are_skipped_once_the_game_begins(conn, secrets, scan, monkeypatch):  # noqa: F811
    pick(conn)
    tries = []
    def again(client):
        tries.append(client)
        return SimpleNamespace(get=lambda wait: None)
    monkeypatch.setattr(forecast, "Scan", again)
    http, failed, polymarket = FakeHttp(), SimpleNamespace(get=lambda: None), World()
    assert reflex.run(conn, ESPN, http, client=polymarket, scan=failed) == _did(checked={"waiting": 1}) and tries == [polymarket]
    assert reflex.run(conn, ESPN, http, client=polymarket) == _did(checked={"waiting": 1}) and len(tries) == 2     # a wallet run has none
    conn.execute("UPDATE reflex_picks SET game_start = now() - interval '1 minute'")
    conn.commit()
    assert reflex.run(conn, ESPN, http, client=polymarket) == _did(checked={"skipped": 1}) and len(tries) == 2 and not http.posts
    assert row(conn)["removed_note"] == "Skipped: its game began before the forecast could be asked"


def test_a_game_that_cannot_be_found_while_espn_is_away_is_asked_about_again(conn, secrets, scan):  # noqa: F811
    utah = {"away": "Devils", "home": "Mammoth", "sport": "nhl"}
    pick(conn, side="Mammoth", kind="moneyline", line=None, **utah)
    w = backing("B", kind="moneyline", outcomes=("New Jersey Devils", "Utah"), line=None, slug="nhl-nj-utah-2026-12-29",
                events=[{"slug": "nhl-nj-utah-2026-12-29", "title": "New Jersey Devils vs. Utah"}])
    w.gamma_sports = lambda: [{"sport": "nhl"}]
    assert reflex.run(conn, Schedule(), FakeHttp(), client=World(), scan=scan(w))["checked"] == {"waiting": 1}
    there = Schedule((("New Jersey", "Devils"), ("Utah", "Mammoth"), 10))
    assert reflex.run(conn, there, FakeHttp(), client=World(), scan=scan(w))["checked"] == {"backed": 1}


def test_a_skipped_pick_offered_again_is_checked_again(conn, secrets, scan):  # noqa: F811
    pick(conn)
    http = FakeHttp()
    assert reflex.run(conn, ESPN, http, client=World(), scan=scan(backing("B")))["checked"] == {"skipped": 1}
    conn.execute("UPDATE reflex_picks SET odds = -105, placed_at = now(), removed_at = NULL")
    conn.commit()
    assert reflex.run(conn, ESPN, http, client=World(), scan=scan(backing("A"))) == _did(checked={"backed": 1}, sent=1)
    assert "−105" in http.posts[0]["content"] and row(conn)["skipped_at"] is None and row(conn)["removed_note"] is None


def test_a_backed_pick_whose_message_failed_is_sent_without_asking_again(conn, secrets, scan):  # noqa: F811
    pick(conn)
    now = scan(backing("A"))
    assert reflex.run(conn, ESPN, FakeHttp(500), client=World(), scan=now)["sent"] == "failed"
    conn.execute("UPDATE reflex_picks SET game_start = now() - interval '1 minute'")
    conn.commit()
    assert reflex.run(conn, ESPN, FakeHttp(), client=World(), scan=now)["sent"] == 1 and now.asked == 1


def test_what_was_sent_before_the_check_came_is_not_checked(conn, secrets, scan):  # noqa: F811
    pick(conn)
    conn.execute("UPDATE reflex_picks SET sent_at = now()")
    conn.commit()
    now = scan(backing("B"))
    assert reflex.run(conn, ESPN, FakeHttp(), client=World(), scan=now) == _did()
    assert reflex.run(conn, ESPN, FakeHttp(), again=True, client=World(), scan=now) == _did(sent=1) and now.asked == 0


def test_switched_off_every_pick_is_sent(conn, secrets, scan):  # noqa: F811
    pick(conn)
    pick(conn, "far", hours=60)
    conn.execute("UPDATE model_params SET value = 0 WHERE key = 'reflex_forecast'")
    conn.commit()
    http, now = FakeHttp(), scan(backing("B"))
    assert reflex.run(conn, ESPN, http, client=World(), scan=now) == _did(sent=2) and now.asked == 0
    assert "Forecast" not in http.posts[0]["embeds"][0]["description"]


def test_a_run_before_the_nightly_adds_the_columns_itself(conn, secrets, scan):  # noqa: F811
    conn.execute("ALTER TABLE reflex_picks " + ", ".join(f"DROP COLUMN {c}" for c in reflex_prices.COLUMNS))
    conn.execute("DELETE FROM model_params WHERE key LIKE 'reflex%'")
    conn.commit()
    pick(conn)
    assert reflex.run(conn, ESPN, FakeHttp(), client=World(), scan=scan(backing("A"))) == _did(checked={"backed": 1}, sent=1)


# ---- the closing price ------------------------------------------------------------------------------------------------------------

def begun(hours=-1.0, **kw):
    """A game that began an hour ago. Its first outcome traded at 50 cents when the picks' odds were taken, two hours before, and
    at 54 just before the start; then in play."""
    w = World().market("m1", hours=hours, **kw)
    quoted(w, "m1", mid=.50, minutes_ago=181)
    quoted(w, "m1", mid=.54, minutes_ago=62)
    return quoted(w, "m1", mid=.90, minutes_ago=30)


def taken(conn, hours=2.0):
    conn.execute("UPDATE reflex_picks SET placed_at = now() - make_interval(mins => %s)", (int(60 * (hours + 1)),))
    conn.commit()


def store(conn, world):
    """The wallets we follow have traded there, so the database has the market."""
    catalogue.store_markets(conn, [catalogue.parse_market(m, {"nba"}) for m in world.markets.values()])
    conn.commit()


def test_the_closing_price_of_picks_sent_removed_and_skipped(conn, secrets):  # noqa: F811
    pick(conn, "sent", hours=-1)
    pick(conn, "removed", "Trail Blazers", line=4.5, hours=-1)
    pick(conn, "skipped", hours=-1)
    taken(conn)
    conn.execute("UPDATE reflex_picks SET sent_at = placed_at WHERE id <> 'skipped'")
    conn.execute("UPDATE reflex_picks SET removed_at = placed_at, removed_sent_at = placed_at WHERE id = 'removed'")
    conn.execute("UPDATE reflex_picks SET skipped_at = placed_at, removed_at = placed_at, checked_at = placed_at, pm_condition = 'm1', "
                 "pm_token = 'm1A', pm_line = -4.5 WHERE id = 'skipped'")
    store(conn, begun())
    assert reflex.run(conn, ESPN, FakeHttp(), client=begun()) == _did(closed=3)
    for id, at, close, line in (("sent", .50, .54, -4.5), ("removed", .50, .46, 4.5), ("skipped", .50, .54, -4.5)):
        r = row(conn, id)
        assert (r["pm_price"], r["pm_close"], r["pm_line"]) == (pytest.approx(at), pytest.approx(close), line) and r["closed_at"]
    assert reflex.run(conn, ESPN, FakeHttp(), client=begun()) == _did()                     # read once


@pytest.mark.parametrize("stored, line, close", [(-4.5, -4.5, .54), (-6.5, -5.5, .40)])
def test_the_close_is_read_on_the_nearest_line_there_is_by_then(conn, secrets, stored, line, close):  # noqa: F811
    """The check found only the next line (-5.5); since then the wallets we follow have traded another one."""
    pick(conn, hours=-1)
    taken(conn)
    conn.execute("UPDATE reflex_picks SET sent_at = placed_at, pm_condition = 'next', pm_token = 'nextA', pm_line = -5.5")
    store(conn, begun(line=stored))
    world = quoted(begun(line=stored).market("next", hours=-1, line=-5.5), "next", mid=.40, minutes_ago=62)
    assert reflex.run(conn, ESPN, FakeHttp(), client=world) == _did(closed=1)
    assert (row(conn)["pm_line"], row(conn)["pm_close"]) == (line, pytest.approx(close))


@pytest.mark.parametrize("hours", [-1, -60])
def test_a_market_moved_to_a_later_start_waits_for_it(conn, secrets, hours):  # noqa: F811
    """hours: when the game was to start. The market's own start comes after that."""
    pick(conn, hours=hours)
    taken(conn)
    conn.execute("UPDATE reflex_picks SET sent_at = placed_at, pm_condition = 'm1', pm_token = 'm1A', pm_line = line")
    conn.commit()
    assert reflex.run(conn, ESPN, FakeHttp(), client=begun(hours=5)) == _did() and row(conn)["closed_at"] is None
    assert reflex.run(conn, ESPN, FakeHttp(), client=begun()) == _did(closed=1)


def test_a_price_long_out_of_date_is_no_closing_price(conn, secrets):  # noqa: F811
    pick(conn, hours=-1)
    taken(conn)
    conn.execute("UPDATE reflex_picks SET sent_at = placed_at")
    world = quoted(World().market("m1", hours=-1), "m1", minutes_ago=8 * 60)
    store(conn, world)
    assert reflex.run(conn, ESPN, FakeHttp(), client=world) == _did() and row(conn)["pm_close"] is None
    assert reflex.run(conn, ESPN, FakeHttp(), client=begun()) == _did(closed=1)             # the feed was behind


@pytest.mark.parametrize("world, market", [(World(), None), (World().market("m1", hours=-20), "m1")])
def test_a_pick_without_a_price_at_polymarket_is_given_up_after_two_days(conn, secrets, world, market):  # noqa: F811
    """Polymarket has no market for it, or one that nobody has traded."""
    pick(conn, hours=-20)
    conn.execute("UPDATE reflex_picks SET sent_at = placed_at, result = 'won', profit = 1, flat_profit = 1, result_sent_at = now(), "
                 "pm_condition = %s, pm_token = %s, pm_line = line", (market, market and market + "A"))
    conn.commit()
    assert reflex.run(conn, ESPN, FakeHttp(), client=world) == _did() and row(conn)["closed_at"] is None
    conn.execute("UPDATE reflex_picks SET game_start = now() - interval '49 hours'")
    conn.commit()
    assert reflex.run(conn, ESPN, FakeHttp(), client=world) == _did() and row(conn)["closed_at"] and row(conn)["pm_close"] is None


# ---- the record -------------------------------------------------------------------------------------------------------------------

def test_removed_and_skipped_picks_and_the_closing_prices_have_lines_of_their_own(conn, secrets):  # noqa: F811
    final = Schedule((NETS, BLAZERS, -5, (110, 100)))                                       # the Nets by 10
    for id, side, line, odds in (("one", "Nets", -4.5, -110), ("two", "Nets", -9.5, 105), ("removed", "Trail Blazers", 4.5, -110),
                                 ("skipped", "Nets", -5.5, -120), ("skipped too", "Trail Blazers", 9.5, -110), ("unheard", "Nets", -3.5, 100)):
        pick(conn, id, side, line=line, odds=odds, hours=-5)
    conn.execute("UPDATE reflex_picks SET closed_at = now(), pm_line = line, pm_close = 0.55, checked_at = placed_at")
    conn.execute("UPDATE reflex_picks SET pm_line = -8.5 WHERE id = 'two'")                 # another line: no price for these odds
    conn.execute("UPDATE reflex_picks SET pm_close = 0.50 WHERE id = 'skipped'")
    conn.execute("UPDATE reflex_picks SET sent_at = placed_at WHERE id IN ('one', 'two', 'removed')")
    conn.execute("UPDATE reflex_picks SET removed_at = placed_at WHERE id NOT IN ('one', 'two')")
    conn.execute("UPDATE reflex_picks SET removed_sent_at = placed_at WHERE id = 'removed'")
    conn.execute("UPDATE reflex_picks SET skipped_at = placed_at WHERE id LIKE 'skipped%'")
    conn.commit()
    http = FakeHttp()
    assert reflex.run(conn, final, http, client=World()) == _did(graded=6, settled_posted=2)
    (body,) = http.posts
    assert body["content"] == "Reflex: 2 settled, +$195.91 · record 2–0, +1.96u"            # $90.91 and $105, and none of the others
    block = body["embeds"][-1]["description"].split("```")[1]
    assert block.endswith("\nGrade A   2–0     +1.96u\n"
                          "\nNot counted\nRemoved   0–1     −1.00u\nSkipped   1–1     −0.17u\n"
                          "\nOdds vs Polymarket's close\nCounted   +5.0%   beat 1/1\nRemoved   +5.0%   beat 1/1\nSkipped   −1.7%   beat 1/2\n")
    assert max(map(len, block.splitlines())) <= 30                                          # a phone's width
