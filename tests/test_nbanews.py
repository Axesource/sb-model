"""NBA injury news since a bettor bought (sbmodel/nbanews.py), on reports written here; nothing is downloaded."""
from datetime import datetime

import pytest

from sbmodel import nbanews
from sbmodel.nbanews import EASTERN, Reports

DAY = datetime(2026, 12, 23)
START = datetime(2026, 12, 23, 19, 30)


def epoch(t):
    return t.replace(tzinfo=EASTERN).timestamp()


def row(team, player=None, status=None, reason="Injury/Illness - Left Ankle; Sprain", day="12/23/2026"):
    return {"Game Date": day, "Game Time": "07:30 (ET)", "Matchup": "UTA@NYK", "Team": team, "Player Name": player,
            "Current Status": status, "Reason": reason}


def unfiled(team, day="12/23/2026"):
    return row(team, reason="NOT YET SUBMITTED", day=day)


JAZZ, KNICKS = "Utah Jazz", "New York Knicks"
OLD = [row(JAZZ, "Green, Josh", "Out"), row(KNICKS, "Brunson, Jalen", "Questionable")]


class League:
    """The league's file server: the reports by their time."""

    def __init__(self, reports):
        self.reports, self.asked = reports, []

    def __call__(self, mark):
        self.asked.append(mark)
        got = self.reports.get(mark)
        if isinstance(got, Exception):
            raise got
        return got


def ask(reports, bought=DAY.replace(hour=9, minute=5), now=DAY.replace(hour=15, minute=41), title="Jazz vs. Knicks",
        side=None, **kw):
    return Reports(League(reports), **kw).news(title, epoch(START), epoch(bought) if bought else None, epoch(now), side)


def at(hour, minute=0, day=23):
    return datetime(2026, 12, day, hour, minute)


@pytest.mark.parametrize("latest, news, what", [
    (OLD, False, "no change on either team"),
    # The reason's wording, a player cleared from probable to play and a G League assignment aren't news.
    ([row(JAZZ, "Green, Josh", "Out", "Injury/Illness - Left Foot; Soreness"), OLD[1],
      row(JAZZ, "Kessler, Walker", "Probable"), row(KNICKS, "Dadiet, Pacome", "Out", "G League - On Assignment")],
     False, "no change on either team"),
    ([OLD[0], row(KNICKS, "Brunson, Jalen", "Out")], True,
     "Jalen Brunson questionable to out (Knicks)"),
    # Off the report is available; a new name was available before.
    ([row(JAZZ, "Markkanen, Lauri", "Doubtful"), OLD[1]], True,
     "Josh Green out to available (Jazz); Lauri Markkanen available to doubtful (Jazz)"),
    ([OLD[0], unfiled(KNICKS)], None, "Knicks haven't filed their NBA injury report yet"),
    ([OLD[0]], None, "Knicks not on the NBA injury report"),
    ([OLD[0], row(KNICKS, "Brunson, Jalen", "Unsure")], None,
     "unknown status on the NBA injury report for Knicks: unsure"),
])
def test_the_latest_report_against_the_one_when_they_bought(latest, news, what):
    assert ask({at(9): OLD, at(15, 30): latest}) == {"news": news, "what": what}


BACK = "Jalen Brunson questionable to available (Knicks)"
GONE = "Jalen Brunson questionable to out (Knicks)"


@pytest.mark.parametrize("status, side, hurts", [
    ("Available", "Knicks", False), ("Available", "Jazz", True), ("Available", "Over", False), ("Available", "Under", True),
    ("Out", "Knicks", True), ("Out", "Jazz", False), ("Out", "Over", True), ("Out", "Under", False),
    ("Available", "Nets", True), ("Out", None, True),       # a side that isn't in the game: any change counts
])
def test_only_news_against_the_side_we_bet_counts(status, side, hurts):
    """Hasan, Dec 26: "don't cancel bets for injury news that is in our favour like curry being available"."""
    what = BACK if status == "Available" else GONE
    assert ask({at(9): OLD, at(15, 30): [OLD[0], row(KNICKS, "Brunson, Jalen", status)]}, side=side) == (
        {"news": True, "what": what} if hurts else {"news": False, "what": what, "helps": True})


def test_news_both_ways_is_news_and_only_what_hurts_is_named():
    both = [row(JAZZ, "Green, Josh", "Out"), row(JAZZ, "Markkanen, Lauri", "Out"), row(KNICKS, "Brunson, Jalen", "Out")]
    reports = {at(9): OLD, at(15, 30): both}
    assert ask(reports, side="Knicks") == {"news": True, "what": GONE}
    assert ask(reports, side="Jazz")["what"] == "Lauri Markkanen available to out (Jazz)"
    assert ask(reports, side="Under")["helps"] and ask(reports, side="Over")["news"]
    # Questionable to doubtful is worse; doubtful to questionable is better.
    worse = [OLD[0], row(KNICKS, "Brunson, Jalen", "Doubtful")]
    assert ask({at(9): OLD, at(15, 30): worse}, side="Knicks")["news"] is True
    assert ask({at(9): worse, at(15, 30): OLD}, side="Knicks").get("helps") is True


def test_a_long_list_of_changes_is_cut_short():
    latest = OLD + [row(JAZZ, f"Player{i}, Some", "Out") for i in range(5)]
    n = ask({at(9): OLD, at(15, 30): latest})
    assert n["news"] and n["what"].endswith("Some Player2 available to out (Jazz) and 2 more"), n


def test_the_report_in_force_is_the_last_one_posted_by_then():
    # 9:05 falls back past the missing 9:00 to 8:45; the one posted at 9:15, after they bought, is not used.
    out = [OLD[0], row(KNICKS, "Brunson, Jalen", "Out")]
    assert ask({at(8, 45): OLD, at(9, 15): out, at(15, 30): OLD})["news"] is False
    assert ask({at(8, 45): OLD, at(15): out})["news"] is True
    # A latest report over 75 minutes old isn't the latest news.
    assert ask({at(9): OLD, at(14, 15): OLD}) == {"news": None, "what": "no NBA injury report in the last 75 minutes"}


def test_a_team_that_hadnt_filed_is_compared_with_its_last_game():
    before = [unfiled(JAZZ), unfiled(KNICKS), row(JAZZ, "Green, Josh", "Out", day="12/22/2026")]
    knicks = [row(KNICKS, "Brunson, Jalen", "Questionable", day="12/20/2026")]
    reports = {at(9): before, at(23, 45, day=20): knicks, at(15, 30): OLD}
    assert ask(reports)["news"] is False           # the Jazz's own game the night before, the Knicks' three days back
    reports[at(23, 45, day=20)] = [row(KNICKS, "Brunson, Jalen", "Available", day="12/20/2026")]
    assert ask(reports)["what"] == "Jalen Brunson available to questionable (Knicks)"
    del reports[at(23, 45, day=20)]
    assert ask(reports) == {"news": None, "what": "no NBA injury report from back then"}


def test_the_nets_are_not_the_hornets():
    day = [row("Charlotte Hornets", "Miller, Brandon", "Out"), row("Brooklyn Nets", "Traore, Nolan", "Out"),
           row("San Antonio Spurs", "Fox, De'Aaron", "Out"), row("Portland Trail Blazers", "Morant, Ja", "Out")]
    for title in ("Spurs vs. Nets", "Trail Blazers vs. Hornets - More Markets"):
        assert ask({at(9): day, at(15, 30): day}, title=title)["news"] is False, title
    assert ask({at(9): day, at(15, 30): day}, title="Slam Dunk Contest")["news"] is None


def test_a_report_that_cant_be_read_is_no_answer():
    n = ask({at(9): OLD, at(15, 30): ConnectionError("down")})
    assert n == {"news": None, "what": "the NBA injury report couldn't be read"}
    assert ask({at(9): OLD, at(15, 30): OLD}, bought=None)["what"] == "no time to look back to"
    assert ask({at(9): OLD, at(15, 30): OLD}, budget_s=-1)["news"] is None


@pytest.mark.parametrize("latest, news, asked", [(OLD, False, [at(15, 30), at(9)]),
                                                 (ConnectionError("down"), None, [at(15, 30)])])
def test_each_report_is_asked_for_once_a_run(latest, news, asked):
    league = League({at(9): OLD, at(15, 30): latest})
    reports = Reports(league)
    for _ in range(3):
        assert reports.news("Jazz vs. Knicks", epoch(START), epoch(at(9, 5)), epoch(at(15, 41)))["news"] is news
    assert league.asked == asked


def test_the_league_file_and_its_rows(monkeypatch):
    """fetch asks the package for the file's address, downloads it and has the package read it; a file the league
    doesn't have is None, and any other answer is an error."""
    import sys
    import types

    import httpx
    pd = pytest.importorskip("pandas")
    injury = types.SimpleNamespace(
        gen_url=lambda t: f"https://example.test/Injury-Report_{t:%Y-%m-%d_%I_%M%p}.pdf",
        get_reportdata=lambda t, local, localdir, return_df: pd.DataFrame([OLD[0], unfiled(KNICKS)]))
    monkeypatch.setitem(sys.modules, "nbainjuries", types.SimpleNamespace(injury=injury))
    answer = {"status": 200}
    monkeypatch.setattr(nbanews.httpx, "get", lambda url, **kw: httpx.Response(
        answer["status"], content=b"%PDF", request=httpx.Request("GET", url)))
    rows = nbanews.fetch(at(15, 30))
    assert rows[0]["Player Name"] == "Green, Josh" and rows[1]["Player Name"] is None
    assert list(nbanews.listings(rows).values()) == [{"Green, Josh": "out"}, None]
    answer["status"] = 404
    assert nbanews.fetch(at(15, 30)) is None
    answer["status"] = 503
    with pytest.raises(httpx.HTTPStatusError):
        nbanews.fetch(at(15, 30))
