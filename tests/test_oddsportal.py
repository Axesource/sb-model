"""Sportsbook odds as a fair price (research/oddsportal.py), on records in OddsHarvester's format; no site is read."""
from datetime import datetime, timedelta, timezone

import pytest

from research import oddsportal as O

START = datetime(2026, 12, 20, 23, 0, tzinfo=timezone.utc)
LOGGED = START - timedelta(hours=5)


def history(opened, then=()):
    """An outcome's odds: its opening price a day before, then (hours before the start, odds)."""
    at = lambda h: (START - timedelta(hours=h)).replace(tzinfo=None).isoformat()
    return {"opening_odds": {"timestamp": at(24), "odds": opened},
            "odds_history": [{"timestamp": at(h), "odds": o} for h, o in then]}


def entry(book, labels, now, blocks=None, **kw):
    return {**dict(zip(labels, map(str, now))), "bookmaker_name": book, "odds_history_data": blocks or [], **kw}


def record(sport="nba", home="Cleveland Cavaliers", away="Utah Jazz", **markets):
    return {"sport": sport, "start": START, "home_team": home, "away_team": away, **markets}


def side(market_type="moneyline", outcome="Jazz", question="Jazz vs. Cavaliers", line=None, sport="nba",
         title="Jazz vs. Cavaliers", **kw):
    return {"sport": sport, "market_type": market_type, "event_title": title, "question": question,
            "outcome": outcome, "line": line, "game_start": START, "logged_at": LOGGED, **kw}


@pytest.fixture(autouse=True)
def even_margin(monkeypatch):
    """The margin shared in proportion, so the tests read without the shin package (its own test uses it)."""
    monkeypatch.setattr(O, "no_vig", lambda odds: [(1 / o) / sum(1 / x for x in odds) for o in odds])


ML = ("1", "2")
AH = ("handicap_team_1", "handicap_team_2")
OU = ("odds_over", "odds_under")


def test_the_price_when_logged_not_the_closing_one():
    e = entry("Pinnacle", ML, (1.25, 5.0), [history(1.5, [(8, 4 / 3), (1, 1.25)]), history(3.0, [(8, 4.0), (1, 5.0)])])
    g = [record(home_away_market=[e])]
    assert O.book_prices(side(), g, LOGGED) == {"Pinnacle": pytest.approx(0.25)}
    assert O.book_prices(side(outcome="Cavaliers"), g, LOGGED)["Pinnacle"] == pytest.approx(0.75)
    assert O.book_prices(side(), g, None)["Pinnacle"] == pytest.approx(0.2)
    # Before the book opened, or with a pulled price or no history, there is none.
    assert O.book_prices(side(), g, START - timedelta(hours=30)) == {}
    assert O.book_prices(side(), [record(home_away_market=[{**e, "blocked_outcomes": ["2"]}])], None) == {}
    assert O.book_prices(side(), [record(home_away_market=[{**e, "odds_history_data": []}])], LOGGED) == {}


def test_a_spread_is_read_at_the_same_line_for_the_right_team():
    g = [record(**{"asian_handicap_games_-7_5_games_market": [entry("A", AH, (1.6, 2.4))],
                   "asian_handicap_games_+7_5_games_market": [entry("A", AH, (1.01, 21.0))]})]
    q = "Spread: Cavaliers (-7.5)"                    # the home side gives 7.5
    assert O.book_prices(side("spreads", "Jazz", q, -7.5), g, None)["A"] == pytest.approx(0.4)
    assert O.book_prices(side("spreads", "Cavaliers", q, -7.5), g, None)["A"] == pytest.approx(0.6)
    # The same bet named from the visitors' side reads the home side's +7.5.
    q = "Spread: Jazz (-7.5)"
    assert O.book_prices(side("spreads", "Cavaliers", q, -7.5), g, None)["A"] == pytest.approx(21 / 22.01)
    assert O.book_prices(side("spreads", "Jazz", "Spread: Cavaliers (-6.5)", -6.5), g, None) == {}
    # American football's handicaps come labelled 1 and 2.
    g = [record("nfl", "Atlanta Falcons", "Baltimore Ravens", **{"asian_handicap_+3_5_market": [entry("A", ML, (1.6, 2.4))]})]
    ravens = side("spreads", "Ravens", "Spread: Ravens (-3.5)", -3.5, "nfl", "Falcons vs. Ravens")
    assert O.book_prices(ravens, g, None)["A"] == pytest.approx(0.4)


def test_totals_and_soccer_yes_no():
    g = [record(over_under_games_224_5_market=[entry("A", OU, (1.6, 2.4))]),
         record("epl", "Arsenal", "Manchester Utd", **{"1x2_market": [entry("A", ("1", "X", "2"), (2.0, 4.0, 4.0))]})]
    q = "Jazz vs. Cavaliers: O/U 224.5"
    assert O.book_prices(side("totals", "Under", q, 224.5), g, None)["A"] == pytest.approx(0.4)
    epl = {"sport": "epl", "title": "Arsenal FC vs. Manchester United FC"}
    for question, outcome, p in (("Will Arsenal FC win on 2026-12-20?", "No", 0.5),
                                 ("Will Manchester United FC win on 2026-12-20?", "Yes", 0.25),
                                 ("Will Arsenal FC vs. Manchester United FC end in a draw?", "No", 0.75)):
        assert O.book_prices(side(outcome=outcome, question=question, **epl), g, None)["A"] == pytest.approx(p)


def test_only_the_same_game_and_bet_types_that_mean_the_same():
    m = {"home_away_market": [entry("A", ML, (1.6, 2.4))], "over_under_5_5_market": [entry("A", OU, (1.6, 2.4))]}
    assert O.book_prices(side(), [{**record(**m), "start": START + timedelta(days=2)}], None) == {}
    assert O.book_prices(side(title="Jazz vs. Kings"), [record(**m)], None) == {}
    nhl = {"sport": "nhl", "title": "Blues vs. Stars"}
    g = [record("nhl", "Dallas Stars", "St.Louis Blues", **m)]
    assert O.book_prices(side("totals", "Over", "Blues vs. Stars: O/U 5.5", 5.5, **nhl), g, None) == {}
    assert O.book_prices(side(outcome="Blues", **nhl), g, None)["A"] == pytest.approx(0.4)


def test_pinnacle_before_the_median():
    assert O.fair({"A": 0.5, "Pinnacle": 0.44, "B": 0.6}) == (0.44, "pinnacle")
    assert O.fair({"A": 0.5, "C": 0.52, "B": 0.6}) == (0.52, "median")
    assert O.fair({}) == (None, None)


def test_the_cap_only_lowers_the_fair_price():
    prm = {"bankroll": 10_000.0, "unit": 100.0, "rule_kelly_fraction": 1.0, "rule_min_edge_pct": 0.0,
           "rule_min_stake_units": 0.5}
    r = {"check": None, "fails": None, "fair": 0.55, "edge": 0.1, "kelly": 1000, "stage": 99}
    assert O.capped(r, 0.5, None, prm) is r and O.capped(r, 0.5, 0.6, prm) is r
    lower = O.capped(r, 0.5, 0.52, prm)
    assert lower["check"] is None and lower["kelly"] == 400 and lower["edge"] == pytest.approx(0.04)
    assert O.capped(r, 0.5, 0.501, prm)["check"] == "minimum"
    assert O.capped(r, 0.5, 0.5, prm)["check"] == O.capped(r, 0.5, 0.45, prm)["check"] == "edge"
    failed = {**r, "check": "size"}
    assert O.capped(failed, 0.5, 0.45, prm) is failed


def test_what_a_game_needs_and_its_link():
    q = "Spread: Cavaliers (-7.5)"
    sides = [side(), side("spreads", "Jazz", q, -7.5), side("totals", "Over", line=224.5), side("totals", line=224.0)]
    assert O.wanted_tokens(sides) == ["asian_handicap_games_+7_5_games", "asian_handicap_games_-7_5_games",
                                      "home_away", "over_under_games_224_5"]
    url = "https://www.oddsportal.com/basketball/h2h/{}-KYD9hVEm/{}-ngegZ8bg/#{}"
    rows = [{"match_link": url.format("utah-jazz", "cleveland-cavaliers", "early123"), "match_day": "2026-12-11"},
            {"match_link": url.format("cleveland-cavaliers", "utah-jazz", "right123"), "match_day": "2026-12-20"},
            {"match_link": url.format("utah-jazz", "chicago-bulls", "other123"), "match_day": "2026-12-20"}]
    assert O.find_link(rows, ["Jazz", "Cavaliers"], START).endswith("#right123")
    assert O.find_link(rows, ["Jazz", "Kings"], START) is None


def test_collecting_needs_a_go_ahead(monkeypatch):
    monkeypatch.delenv("ODDSPORTAL_OK", raising=False)
    monkeypatch.setattr(O, "harvest", lambda *a: pytest.fail("a page was read"))
    with pytest.raises(SystemExit, match="terms"):
        O.collect([])


def test_the_study(monkeypatch):
    from sbmodel import rules as R
    g = [record(home_away_market=[entry("Pinnacle", ML, (1.6, 2.4), [history(1.6), history(2.4)])])]   # Jazz 40%
    base = dict(price=0.38, close=0.40, payout_=1.0, fill=True, is_pick=False, stake=None, key="g", token_id="t")
    sides = [side(**base), side(**{**base, "price": 0.45, "token_id": "u", "logged_at": LOGGED + timedelta(hours=1)}),
             side(title="Jazz vs. Kings", **{**base, "token_id": "v"})]
    past = {"record": {("nba", "moneyline"): [0.3] * 60}, "both_pct": 0, "sold_pct": 0}
    tail = ({"name": "x", "wallet": "w", "sport": "nba", "market_type": "moneyline", "avg_price": 0.45, "stake": 9,
             "median_stake": 5}, past, False)
    prm = {**R.DEFAULTS, "rule_max_drop_pct": 50}
    out = O.study(sides, [[tail]] * 3, prm, g)
    assert (out["priced"], out["price_from"], out["books"]) == (2, {"pinnacle": 2}, {"Pinnacle": 2})
    under = out["filled_by_book"]["pinnacle"]
    assert under["priced_under_book_fair"]["n"] == under["priced_at_or_over_it"]["n"] == 1
    assert out["rules"]["capped_at_book"]["new"]["bets"] == 1
    assert out["rules"]["capped_at_book"]["new"]["avg_stake"] < out["rules"]["as_they_are"]["new"]["avg_stake"] + 1
    assert out["polymarket_close_vs_book_close"] == {"n": 2, "mean_pts": 0.0, "mean_abs_pts": 0.0}


def test_shin_takes_more_margin_from_the_longshot(monkeypatch):
    pytest.importorskip("shin")
    monkeypatch.undo()
    p = O.no_vig([1.2, 5.0])
    assert sum(p) == pytest.approx(1) and p[1] < (1 / 5) / (1 / 1.2 + 1 / 5)
    assert O.no_vig([2.1, 2.1]) is None
