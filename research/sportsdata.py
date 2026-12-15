"""Outside game data for the research jobs: sportsbook closing lines, schedules, results, team ratings and pre-game
injury snapshots, from two open data projects. Read-only and research-only: nothing here touches the database or the
live card.

- NFL: nflverse, through `nflreadpy` (MIT; data CC-BY 4.0). `load_schedules` carries each game's closing moneylines,
  spread and total, plus rest days, QBs, weather and the result. (`nfl_data_py`, the older package, is deprecated by
  nflverse in favour of nflreadpy and pins pandas < 2, so it isn't used.)
- College football, men's college basketball, NHL: the SportsDataverse, through `sportsdataverse` (MIT). Schedules
  and results for all three, ESPN's spread and total for college football, men's college basketball team ratings,
  and NHL pre-game snapshots (injuries and probable goalies, each stamped with when it was seen).

Both read files their projects publish as GitHub release assets, so they work from GitHub Actions and from any
machine that can reach github.com. Each table is cached as a parquet file under `research/data/external/`
(`EXTERNAL_DATA` to move it; ignored by git), refreshed when older than `max_age_h`. Bulk history stays in these
files: none of it goes into Supabase.

Install: `pip install -r research/requirements-data.txt`.
"""
from __future__ import annotations

import os
import time
import warnings
from pathlib import Path
from typing import Callable, Iterable

import pandas as pd

from sbmodel import espn as E

CACHE = Path(os.environ.get("EXTERNAL_DATA", "research/data/external"))

# One row per game, whatever the source. Lines are the closing ones where the source says so (nflverse); ESPN's
# college football line is the last one ESPN showed. home_spread is the home side's handicap: -3.5 means the home
# side is favoured by 3.5.
COLUMNS = ["sport", "season", "game_id", "start", "home", "away", "home_names", "away_names",
           "home_ml", "away_ml", "home_spread", "total", "home_score", "away_score", "completed", "source"]


def seasons_list(seasons: int | Iterable[int]) -> list[int]:
    return [int(seasons)] if isinstance(seasons, (int, str)) else sorted({int(s) for s in seasons})


def season_of(sport: str, ts: int) -> int:
    """The season a game at epoch `ts` belongs to, in each source's own numbering: NFL and college football by the
    year the season starts (a February 2027 playoff game is 2026), college basketball and the NHL by the year it
    ends (the 2026-27 season is 2027)."""
    t = pd.Timestamp(ts, unit="s", tz="UTC")
    if sport in ("nfl", "cfb"):
        return t.year if t.month >= 3 else t.year - 1
    return t.year + 1 if t.month >= 8 else t.year


def cached(name: str, load: Callable[[], pd.DataFrame], max_age_h: float = 12.0) -> pd.DataFrame:
    """`load()`, kept as CACHE/<name>.parquet and reused until it is `max_age_h` hours old."""
    path = CACHE / f"{name}.parquet"
    if path.exists() and time.time() - path.stat().st_mtime < max_age_h * 3600:
        return pd.read_parquet(path)
    df = load()
    CACHE.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, index=False)
    return df


def _secs(t: pd.Series) -> pd.Series:
    """UTC timestamps -> epoch seconds (whatever unit pandas stores them in); missing stays missing."""
    return ((t - pd.Timestamp(0, tz="UTC")) // pd.Timedelta(seconds=1)).astype("Int64")


def _epoch(s: pd.Series) -> pd.Series:
    return _secs(pd.to_datetime(s, utc=True, errors="coerce"))


def _num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s, errors="coerce").astype(float)


def _names(*cols: pd.Series) -> pd.Series:
    """Every name a team goes by, joined with '|' (for E.name_score)."""
    df = pd.concat([c.astype("string") for c in cols], axis=1)
    return df.apply(lambda r: "|".join(dict.fromkeys(str(v) for v in r if pd.notna(v) and str(v))), axis=1)


def _quiet(fn, *a, **k):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return fn(*a, **k)


# ---- NFL: nflverse ------------------------------------------------------------------------------------------------

def nfl_games(seasons: int | Iterable[int], max_age_h: float = 12.0) -> pd.DataFrame:
    """NFL games with the closing moneylines, spread and total (nflverse schedules)."""
    ss = seasons_list(seasons)

    def load() -> pd.DataFrame:
        import nflreadpy as nfl
        s = nfl.load_schedules(ss).to_pandas()
        t = nfl.load_teams().to_pandas()[["team_abbr", "team_name", "team_nick"]].drop_duplicates("team_abbr")
        s = s.merge(t.add_prefix("home_"), left_on="home_team", right_on="home_team_abbr", how="left")
        s = s.merge(t.add_prefix("away_"), left_on="away_team", right_on="away_team_abbr", how="left")
        # gameday + gametime are US Eastern.
        start = pd.to_datetime(s["gameday"] + " " + s["gametime"].fillna("13:00"), errors="coerce")
        start = start.dt.tz_localize("America/New_York", ambiguous="NaT", nonexistent="NaT").dt.tz_convert("UTC")
        return pd.DataFrame({
            "sport": "nfl", "season": s["season"].astype(int), "game_id": s["game_id"].astype(str),
            "start": _secs(start),
            "home": s["home_team"], "away": s["away_team"],
            "home_names": _names(s["home_team_nick"], s["home_team_name"], s["home_team"]),
            "away_names": _names(s["away_team_nick"], s["away_team_name"], s["away_team"]),
            "home_ml": _num(s["home_moneyline"]), "away_ml": _num(s["away_moneyline"]),
            # nflverse's spread_line is how many points the home side is favoured by.
            "home_spread": -_num(s["spread_line"]), "total": _num(s["total_line"]),
            "home_score": _num(s["home_score"]), "away_score": _num(s["away_score"]),
            "completed": s["result"].notna(), "source": "nflverse",
        })[COLUMNS]

    return cached(f"nfl_games_{'_'.join(map(str, ss))}", load, max_age_h)


# ---- College football, college basketball, NHL: SportsDataverse ----------------------------------------------------

def cfb_games(seasons: int | Iterable[int], max_age_h: float = 12.0) -> pd.DataFrame:
    """College football games (every division ESPN lists) with ESPN's spread and total where it has one (no
    moneylines)."""
    ss = seasons_list(seasons)

    def load() -> pd.DataFrame:
        from sportsdataverse import cfb
        s = _quiet(cfb.load_cfb_schedule, ss, return_as_pandas=True)
        b = _quiet(cfb.load_cfb_betting, ss, return_as_pandas=True)
        b = b.drop_duplicates("game_id", keep="last")[["game_id", "home_team_spread", "over_under"]]
        s = s.merge(b, on="game_id", how="left")
        return pd.DataFrame({
            "sport": "cfb", "season": s["season"].astype(int), "game_id": s["game_id"].astype(str),
            "start": _epoch(s["start_date"]),
            "home": s["home_team"], "away": s["away_team"],
            "home_names": _names(s["home_team"], s["home_abbreviation"]),
            "away_names": _names(s["away_team"], s["away_abbreviation"]),
            "home_ml": float("nan"), "away_ml": float("nan"),
            "home_spread": _num(s["home_team_spread"]), "total": _num(s["over_under"]),
            "home_score": _num(s["home_points"]), "away_score": _num(s["away_points"]),
            "completed": s["completed"].fillna(False).astype(bool), "source": "sportsdataverse",
        })[COLUMNS]

    return cached(f"cfb_games_{'_'.join(map(str, ss))}", load, max_age_h)


def cbb_games(seasons: int | Iterable[int], max_age_h: float = 12.0) -> pd.DataFrame:
    """Men's college basketball games and results (ESPN schedule; no lines)."""
    ss = seasons_list(seasons)

    def load() -> pd.DataFrame:
        from sportsdataverse import mbb
        s = _quiet(mbb.load_mbb_schedule, ss, return_as_pandas=True)
        return pd.DataFrame({
            "sport": "cbb", "season": s["season"].astype(int), "game_id": s["game_id"].astype(str),
            "start": _epoch(s["start_date"]),
            "home": s["home_display_name"], "away": s["away_display_name"],
            "home_names": _names(s["home_display_name"], s["home_location"], s["home_name"], s["home_abbreviation"]),
            "away_names": _names(s["away_display_name"], s["away_location"], s["away_name"], s["away_abbreviation"]),
            "home_ml": float("nan"), "away_ml": float("nan"), "home_spread": float("nan"), "total": float("nan"),
            "home_score": _num(s["home_score"]), "away_score": _num(s["away_score"]),
            "completed": s["status_type_completed"].fillna(False).astype(bool), "source": "sportsdataverse",
        })[COLUMNS]

    return cached(f"cbb_games_{'_'.join(map(str, ss))}", load, max_age_h)


# The NHL schedule names teams by city only ("New York" is two teams); Polymarket titles use the nickname.
NHL_NICK = {
    "ANA": "Ducks", "BOS": "Bruins", "BUF": "Sabres", "CGY": "Flames", "CAR": "Hurricanes", "CHI": "Blackhawks",
    "COL": "Avalanche", "CBJ": "Blue Jackets", "DAL": "Stars", "DET": "Red Wings", "EDM": "Oilers", "FLA": "Panthers",
    "LAK": "Kings", "MIN": "Wild", "MTL": "Canadiens", "NSH": "Predators", "NJD": "Devils", "NYI": "Islanders",
    "NYR": "Rangers", "OTT": "Senators", "PHI": "Flyers", "PIT": "Penguins", "SJS": "Sharks", "SEA": "Kraken",
    "STL": "Blues", "TBL": "Lightning", "TOR": "Maple Leafs", "UTA": "Mammoth", "VAN": "Canucks",
    "VGK": "Golden Knights", "WSH": "Capitals", "WPG": "Jets",
}


def nhl_games(seasons: int | Iterable[int], max_age_h: float = 12.0) -> pd.DataFrame:
    """NHL games and results (no lines)."""
    ss = seasons_list(seasons)

    def load() -> pd.DataFrame:
        from sportsdataverse import nhl
        s = _quiet(nhl.load_nhl_schedule, ss, return_as_pandas=True)
        return pd.DataFrame({
            "sport": "nhl", "season": s["season"].astype(int), "game_id": s["game_id"].astype(str),
            "start": _epoch(s["game_time"]),
            "home": s["home_team_name"], "away": s["away_team_name"],
            "home_names": _names(s["home_team_abbr"].map(NHL_NICK), s["home_team_name"] + " " +
                                 s["home_team_abbr"].map(NHL_NICK), s["home_team_abbr"]),
            "away_names": _names(s["away_team_abbr"].map(NHL_NICK), s["away_team_name"] + " " +
                                 s["away_team_abbr"].map(NHL_NICK), s["away_team_abbr"]),
            "home_ml": float("nan"), "away_ml": float("nan"), "home_spread": float("nan"), "total": float("nan"),
            "home_score": _num(s["home_score"]), "away_score": _num(s["away_score"]),
            "completed": s["game_state"].isin(["OFF", "FINAL"]), "source": "sportsdataverse",
        })[COLUMNS]

    return cached(f"nhl_games_{'_'.join(map(str, ss))}", load, max_age_h)


def nhl_pregame(seasons: int | Iterable[int], max_age_h: float = 12.0) -> pd.DataFrame:
    """NHL pre-game snapshots: each injury and probable goalie with `valid_from`, when it was first seen, so a
    backtest can use only what was known before a bet (seasons from 2027, the 2026-27 season, on)."""
    ss = seasons_list(seasons)

    def load() -> pd.DataFrame:
        from sportsdataverse import nhl
        return _quiet(nhl.load_nhl_pregame_snapshots, ss, return_as_pandas=True)

    return cached(f"nhl_pregame_{'_'.join(map(str, ss))}", load, max_age_h)


def cbb_ratings(seasons: int | Iterable[int], max_age_h: float = 12.0) -> pd.DataFrame:
    """Men's college basketball team ratings (adjusted offence, defence, margin and tempo), as published now."""
    ss = seasons_list(seasons)

    def load() -> pd.DataFrame:
        from sportsdataverse import mbb
        return _quiet(mbb.load_mbb_ratings, ss, return_as_pandas=True)

    return cached(f"cbb_ratings_{'_'.join(map(str, ss))}", load, max_age_h)


LOADERS = {"nfl": nfl_games, "cfb": cfb_games, "cbb": cbb_games, "nhl": nhl_games}


def games(sport: str, seasons: int | Iterable[int], max_age_h: float = 12.0) -> pd.DataFrame:
    """The games of a Polymarket sport code that has a source here (nfl, cfb, cbb, nhl)."""
    return LOADERS[sport](seasons, max_age_h)


# ---- Joining to Polymarket games ----------------------------------------------------------------------------------

def match(g: pd.DataFrame, teams: list[str], start: int, window_h: float = 6.0, min_score: float = 0.5) -> dict | None:
    """The game in `g` between the two Polymarket `teams` (in title order) starting within `window_h` hours of
    `start`, as a dict with `home_is` = the index in `teams` of the home side; None if no game fits both names."""
    if len(teams) != 2:
        return None
    near = g[(g["start"] - start).abs() <= window_h * 3600]
    best, best_s = None, 0.0
    for row in near.to_dict("records"):
        hn, an = str(row["home_names"]).split("|"), str(row["away_names"]).split("|")
        for home_is in (0, 1):
            sh, sa = E.name_score(teams[home_is], hn), E.name_score(teams[1 - home_is], an)
            s = min(sh, sa)
            if s >= min_score and s > best_s:
                best, best_s = {**row, "home_is": home_is, "match_score": s}, s
    return best


def book_chance(game: dict, team_is_home: bool) -> float | None:
    """The book's no-vig chance that a side wins, from the closing moneylines; None without both prices."""
    ml = {k: game.get(f"{k}_ml") for k in ("home", "away")}
    p = E.no_vig({k: (None if v is None or pd.isna(v) else float(v)) for k, v in ml.items()})
    return p.get("home" if team_is_home else "away")
