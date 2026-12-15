"""research/sportsdata.py and research/book_check.py on canned games (no network). Skipped where pandas isn't
installed (the nightly's test job installs only requirements.txt)."""
import json

import pytest

pd = pytest.importorskip("pandas")

from research import book_check as B  # noqa: E402
from research import sportsdata as SD  # noqa: E402

KICK = 1789318800  # 2026-09-13 17:00 UTC


def games():
    row = dict(sport="nfl", season=2026, home_spread=-3.0, total=44.5, home_score=24.0, away_score=17.0,
               completed=True, source="nflverse")
    return pd.DataFrame([
        {**row, "game_id": "2026_01_CAR_CHI", "start": KICK, "home": "CHI", "away": "CAR",
         "home_names": "Bears|Chicago Bears|CHI", "away_names": "Panthers|Carolina Panthers|CAR",
         "home_ml": -150.0, "away_ml": 130.0},
        {**row, "game_id": "2026_01_NO_DET", "start": KICK, "home": "DET", "away": "NO",
         "home_names": "Lions|Detroit Lions|DET", "away_names": "Saints|New Orleans Saints|NO",
         "home_ml": float("nan"), "away_ml": 200.0},
    ])


def test_season_of():
    assert SD.season_of("nfl", KICK) == 2026
    assert SD.season_of("nfl", 1801000000) == 2026      # 2027-01-26: still the 2026 season
    assert SD.season_of("cbb", 1796000000) == 2027      # 2026-11-30: the 2026-27 season
    assert SD.season_of("nhl", 1780000000) == 2026      # 2026-05-28: the 2025-26 playoffs


def test_match_finds_home_side_either_order():
    g = games()
    m = SD.match(g, ["Panthers", "Bears"], KICK + 600)
    assert m["game_id"] == "2026_01_CAR_CHI" and m["home_is"] == 1
    m = SD.match(g, ["Bears", "Panthers"], KICK)
    assert m["home_is"] == 0
    assert SD.match(g, ["Bears", "Panthers"], KICK + 8 * 3600) is None     # outside the window
    assert SD.match(g, ["Bears", "Packers"], KICK) is None                  # one name doesn't fit


def test_book_chance_takes_out_the_margin():
    g = SD.match(games(), ["Panthers", "Bears"], KICK)
    home, away = SD.book_chance(g, True), SD.book_chance(g, False)
    assert home + away == pytest.approx(1.0)
    assert home == pytest.approx((150 / 250) / (150 / 250 + 100 / 230))
    assert SD.book_chance(SD.match(games(), ["Saints", "Lions"], KICK), True) is None   # one price missing


def test_book_check_run():
    markets = pd.DataFrame([{"condition_id": "0xa", "event_title": "Panthers vs. Bears",
                             "outcomes": json.dumps(["Panthers", "Bears"]), "gs": KICK}])
    base = dict(condition_id="0xa", sport="nfl", market_type="moneyline", gs=KICK)
    cards = pd.DataFrame([
        # Bears (home) at two runs: the first qualifies, the second must not count again.
        {**base, "T": KICK - 7200, "outcome_index": 1, "mid": 0.57, "cost": 0.55, "edge": 0.03, "close": 0.58,
         "profit": 0.8},
        {**base, "T": KICK - 3600, "outcome_index": 1, "mid": 0.58, "cost": 0.56, "edge": 0.025, "close": 0.58,
         "profit": 0.78},
        # Panthers: no edge, and a close read after the game (0) that must be left out.
        {**base, "T": KICK - 7200, "outcome_index": 0, "mid": 0.43, "cost": 0.45, "edge": -0.04, "close": 0.0,
         "profit": -1.0},
    ])
    out = B.run(cards, markets, games())
    assert out["sides"] == 2 and out["sides_matched"] == 1 and out["sides_bad_close"] == 1
    book_bears = SD.book_chance(SD.match(games(), ["Panthers", "Bears"], KICK), True)
    assert out["close_vs_book_pts"]["mean"] == pytest.approx(round(100 * (0.58 - book_bears), 4))
    assert out["bets"]["n"] == 1
    assert out["bets"]["clv_pm_close_pts"]["mean"] == pytest.approx(3.0)
    assert out["bets"]["clv_book_close_pts"]["mean"] == pytest.approx(round(100 * (book_bears - 0.55), 4))
