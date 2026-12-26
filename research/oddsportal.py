"""Past sportsbook odds as an independent fair price, tested on the paper log (Hasan, Dec 23: "add oddsharvester").

The live rules take the fair price from the bettor alone. Hasan's spec takes the lower of the bettor's and a sharp
book's no-vig price; this study asks whether that would have helped, before anything live changes:

1. How many logged sides have a book price, from which books, and was Pinnacle among them?
2. Do the filled sides priced below the book's fair price when they were logged get a better CLV than the others?
3. The live rules on the log as they are, and with the fair price capped at the book's: bets, CLV, ROI, drawdown.

The book's fair price is its odds as they stood when the side was logged (never the closing odds: that would be
look-ahead), with the margin taken out by shin (the `shin` package; it takes more of the margin from longshots, where
books put it). It is Pinnacle's when Pinnacle is listed, otherwise the median of the books there, which are retail
books and no sharp price: the two are always reported apart.

Only the same bet is compared: the same side at the same line, overtime included. In the NHL only the moneyline is
read: its totals are listed without overtime. College basketball is left out (its results run to hundreds a week).

    python -m research.oddsportal collect [--max-games N]    odds for the log's games -> ODDS_DIR/*.json
    python -m research.oddsportal check                      the study -> OUT/oddsportal.json
    python -m research.oddsportal                            both

OddsPortal's terms (https://www.oddsportal.com/terms/) don't permit scraping its content, so `collect` runs only with
ODDSPORTAL_OK=1 set, by someone who has decided to. It loads one page at a time, seconds apart, and only the lines the
log needs. The odds stay in ODDS_DIR, which git ignores. Which books are listed depends on where it runs from.
Tried on Dec 25 from a US cloud machine, on two logged NBA games: closing moneylines from bet365.us, DraftKings,
Fanatics and FanDuel; no Pinnacle, no odds history, and none of the logged lines (a 4.5 spread, a 208.5 total). Without
the history there is no price from when a side was logged, so nothing is priced and the study can't answer from there.
Needs `pip install -r research/requirements-odds.txt` and `playwright install chromium`.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sbmodel import espn as E

ODDS_DIR = Path(os.environ.get("ODDS_DIR", "research/data/oddsportal"))
OUT = Path(os.environ.get("RESEARCH_OUT", "research/results"))
SHARP = "pinnacle"
DELAY_S = 5                      # between page loads
MAX_PAGES = 4                    # result pages read per league, 50 or so games each
GAME_TIMEOUT_S = 600
START_WINDOW = timedelta(hours=6)

# Polymarket sport -> (OddsHarvester sport, league, period, bet types whose terms match Polymarket's)
ALL = ("moneyline", "spreads", "totals")
LEAGUES = {
    "nba": ("basketball", "nba", "full_including_ot", ALL),
    "nfl": ("american-football", "nfl", "full_including_ot", ALL),
    "cfb": ("american-football", "ncaa", "full_including_ot", ALL),
    "nhl": ("ice-hockey", "nhl", "full_including_ot", ("moneyline",)),
    "epl": ("football", "england-premier-league", "full_time", ALL),
    "lal": ("football", "spain-laliga", "full_time", ALL),
    "sea": ("football", "italy-serie-a", "full_time", ALL),
    "bun": ("football", "germany-bundesliga", "full_time", ALL),
    "fl1": ("football", "france-ligue-1", "full_time", ALL),
    "por": ("football", "liga-portugal", "full_time", ALL),
    "ere": ("football", "eredivisie", "full_time", ALL),
}


# ---- what to read -------------------------------------------------------------------------------------------------

def _num(x: float) -> str:
    return f"{abs(x):.1f}".replace(".", "_")


def token(oh_sport: str, market_type: str, home_line: float | None = None) -> str | None:
    """OddsHarvester's name for a market; home_line is the home side's handicap, or the total."""
    if market_type == "moneyline":
        return "1x2" if oh_sport == "football" else "home_away"
    if home_line is None or home_line % 1 != 0.5:     # a whole line can push, and Polymarket's don't
        return None
    games = oh_sport == "basketball"
    if market_type == "totals":
        return f"over_under_{'games_' if games else ''}{_num(home_line)}"
    if market_type == "spreads":
        line = f"{'-' if home_line < 0 else '+'}{_num(home_line)}"
        return f"asian_handicap_games_{line}_games" if games else f"asian_handicap_{line}"
    return None


def wanted_tokens(sides: list[dict]) -> list[str]:
    """The markets one game's logged sides need. Which team is home isn't known yet, so a spread asks for both signs."""
    out = []
    for s in sides:
        sport, _, _, types = LEAGUES[s["sport"]]
        if s["market_type"] not in types:
            continue
        lines = [s["line"], -s["line"]] if s["market_type"] == "spreads" and s["line"] is not None else [s["line"]]
        out += [token(sport, s["market_type"], v) for v in lines]
    return sorted({t for t in out if t})


def link_teams(link: str) -> list[str]:
    """The two teams in a match link: .../h2h/boston-celtics-KYD9hVEm/los-angeles-lakers-ngegZ8bg/#0fwUQJEk"""
    m = re.search(r"/h2h/([^/]+)-\w{8}/([^/]+)-\w{8}/", link)
    return [t.replace("-", " ") for t in m.groups()] if m else []


def find_link(rows: list[dict], teams: list[str], start: datetime) -> str | None:
    """The listed match between the two teams on the game's UTC day (or the day beside it, for a late start)."""
    best = []
    for r in rows:
        theirs, day = link_teams(r["match_link"]), r.get("match_day")
        if len(theirs) != 2 or not day:
            continue
        off = abs((datetime.fromisoformat(day).date() - start.date()).days)
        fits = max(min(E.name_score(teams[0], [a]), E.name_score(teams[1], [b]))
                   for a, b in (theirs, theirs[::-1]))
        if off <= 1 and fits >= 0.5:
            best.append((off, -fits, r["match_link"]))
    return min(best)[2] if best else None


def harvest(args: list[str], out: Path) -> list[dict]:
    """One OddsHarvester run; its records, or none if it failed."""
    cmd = [str(Path(sys.executable).with_name("oddsharvester")), "historic", *args, "--headless", "--timezone", "UTC",
           "--concurrency", "1", "--request-delay", str(DELAY_S), "-f", "json", "-o", str(out)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=GAME_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        print(f"timed out: {out.name}")
        return []
    if "rate limited" in r.stderr + r.stdout:
        raise SystemExit("OddsPortal is refusing requests (rate limited): stopped")
    if r.returncode or not out.exists():
        print(f"nothing for {out.name}: {(r.stderr or r.stdout).strip()[-300:]}")
        return []
    return json.loads(out.read_text())


def collect(sides: list[dict], max_games: int | None = None) -> dict:
    """Read the odds of every logged game that isn't in ODDS_DIR yet."""
    if os.environ.get("ODDSPORTAL_OK") != "1":
        raise SystemExit("OddsPortal's terms don't permit scraping; set ODDSPORTAL_OK=1 to run this anyway")
    ODDS_DIR.mkdir(parents=True, exist_ok=True)
    games = defaultdict(list)
    for s in sides:
        if s["sport"] in LEAGUES:
            games[(s["sport"], s["key"])].append(s)
    listed: dict[str, list[dict]] = {}
    n = Counter()
    for (sport, _), ss in sorted(games.items()):
        if max_games is not None and n["read"] + n["failed"] >= max_games:
            break
        oh_sport, league, period, _ = LEAGUES[sport]
        teams, markets = E.teams_of(ss[0]["event_title"]), wanted_tokens(ss)
        if len(teams) != 2 or not markets:
            n["not comparable"] += 1
            continue
        if sport not in listed:
            listed[sport] = harvest(["-s", oh_sport, "-l", league, "--season", "current", "--links-only",
                                     "--max-pages", str(MAX_PAGES)], ODDS_DIR / f"_links_{sport}.json")
        link = find_link(listed[sport], teams, ss[0]["game_start"])
        if not link:
            n["not listed"] += 1
            continue
        out = ODDS_DIR / f"{sport}_{link.rsplit('#', 1)[-1]}.json"
        if out.exists():
            n["had"] += 1
            continue
        got = harvest(["-s", oh_sport, "--match-link", link, "-m", ",".join(markets), "--period", period,
                       "--odds-history"], out)
        n["read" if got else "failed"] += 1
    return dict(n)


# ---- the odds -----------------------------------------------------------------------------------------------------

def load(folder: Path) -> list[dict]:
    """Every match record in the folder, with its Polymarket sport and start."""
    out = []
    for f in sorted(folder.glob("[!_]*.json")):
        for r in json.loads(f.read_text()):
            start = datetime.strptime(r["match_date"], "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc)
            out.append({**r, "sport": f.name.split("_")[0], "start": start})
    return out


def odds_at(entry: dict, labels: tuple[str, ...], when: datetime | None) -> list[float] | None:
    """A book's odds on each outcome as they stood at `when`, or the last ones shown if None. None if any is missing,
    was pulled, or hadn't been posted by then."""
    if when is None:
        if entry.get("blocked_outcomes"):
            return None
        out = [_float(entry.get(k)) for k in labels]
    else:
        out = []
        blocks = entry.get("odds_history_data") or []
        if len(blocks) != len(labels):
            return None
        for b in blocks:
            points = [*(b.get("odds_history") or []), *([b["opening_odds"]] if b.get("opening_odds") else [])]
            past = [(datetime.fromisoformat(p["timestamp"]).replace(tzinfo=timezone.utc), p["odds"]) for p in points]
            past = [p for p in past if p[0] <= when]
            out.append(_float(max(past, key=lambda p: p[0])[1]) if past else None)
    return out if all(o is not None and o > 1 for o in out) else None


def _float(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def no_vig(odds: list[float]) -> list[float] | None:
    """Chances without the margin (shin). Odds that add up to under 1 have no margin to remove: not a real market."""
    import shin
    if sum(1 / o for o in odds) < 1:
        return None
    return [float(p) for p in shin.calculate_implied_probabilities(odds)]


def find_game(games: list[dict], sport: str, teams: list[str], start: datetime) -> tuple[dict, int] | None:
    """The record of a Polymarket game, and which of its two teams is at home."""
    best, best_s = None, 0.0
    for g in games:
        if g["sport"] != sport or abs(g["start"] - start) > START_WINDOW:
            continue
        for home_is in (0, 1):
            s = min(E.name_score(teams[home_is], [g["home_team"]]), E.name_score(teams[1 - home_is], [g["away_team"]]))
            if s >= 0.5 and s > best_s:
                best, best_s = (g, home_is), s
    return best


def book_prices(side: dict, games: list[dict], when: datetime | None) -> dict[str, float]:
    """{book: its no-vig chance of our side} at `when`."""
    teams = E.teams_of(side["event_title"])
    if side["sport"] not in LEAGUES or len(teams) != 2 or side["market_type"] not in LEAGUES[side["sport"]][3]:
        return {}
    found = find_game(games, side["sport"], teams, side["game_start"])
    ours = E.our_side(side["market_type"], side["question"], side["outcome"])
    if not found or not ours:
        return {}
    game, home_is = found
    oh_sport = LEAGUES[side["sport"]][0]
    mtype, line = side["market_type"], side["line"]

    def is_home(team: str) -> bool | None:
        a, b = E.name_score(team, [teams[home_is]]), E.name_score(team, [teams[1 - home_is]])
        return None if a == b else a > b

    if mtype == "totals":
        if ours["kind"] != "total":
            return {}
        name, labels, at = token(oh_sport, mtype, line), ("odds_over", "odds_under"), 0 if ours["over"] else 1
    elif mtype == "spreads":
        named = re.match(r"\s*Spread:\s*(.+?)\s*\([-+]?[\d.]+\)", side["question"] or "")
        if ours["kind"] != "team" or line is None or not named:
            return {}
        named_home, home = is_home(named.group(1)), is_home(ours["team"])   # the line is the named team's
        if named_home is None or home is None:
            return {}
        name = token(oh_sport, mtype, line if named_home else -line)
        labels, at = ("handicap_team_1", "handicap_team_2"), 0 if home else 1
    else:
        labels = ("1", "X", "2") if oh_sport == "football" else ("1", "2")
        name = token(oh_sport, mtype)
        if ours["kind"] == "draw":
            if "X" not in labels:
                return {}
            at = 1
        else:
            home = is_home(ours.get("team") or "")
            if home is None:
                return {}
            at = 0 if home else len(labels) - 1
    out = {}
    for entry in (game.get(f"{name}_market") or []) if name else []:
        # American football's handicaps are labelled like its moneyline.
        odds = odds_at(entry, labels if labels[0] in entry else ("1", "2"), when)
        p = no_vig(odds) if odds else None
        if p:
            out[entry["bookmaker_name"]] = 1 - p[at] if ours.get("negate") else p[at]
    return out


def fair(prices: dict[str, float]) -> tuple[float | None, str | None]:
    """(the book's fair price, "pinnacle" or "median"): Pinnacle's if it is there, otherwise the books' median."""
    for book, p in prices.items():
        if book.lower().startswith(SHARP):
            return p, SHARP
    return (statistics.median(prices.values()), "median") if prices else (None, None)


# ---- the study ----------------------------------------------------------------------------------------------------

def capped(result: dict, price: float, book: float | None, prm: dict) -> dict:
    """A tail's checked bet (rules.check_bettor) with its fair price no higher than the book's: the edge and stake
    worked out again, and the edge and minimum stake checked again."""
    from sbmodel import rules as R
    if result["check"] is not None or book is None or book >= result["fair"]:
        return result
    r = {**result, "fair": book, "edge": book / price - 1, "kelly": R.kelly_stake(book, price, prm)}
    code = why = None
    if r["edge"] < prm["rule_min_edge_pct"] / 100 or r["edge"] <= 0:
        code, why = "edge", f"edge {100 * r['edge']:.1f}% at the sportsbooks' fair price"
    elif r["kelly"] < prm["rule_min_stake_units"] * prm["unit"]:
        code, why = "minimum", f"stake ${r['kelly']} at the sportsbooks' fair price"
    if code:
        r.update(check=code, fails=why, stage=R.CHECKS.index(code))
    return r


def _clvs(items: list[dict]) -> dict:
    c = [100 * (s["close"] / s["price"] - 1) for s in items]
    return {"n": len(c), "clv_pct": round(statistics.fmean(c), 2) if c else None,
            "se": round(statistics.stdev(c) / len(c) ** 0.5, 2) if len(c) > 1 else None}


def study(sides: list[dict], tails: list[list], prm: dict, games: list[dict]) -> dict:
    """The three questions on the log's sides (rulecheck._sides, with question and line) and their tails."""
    from sbmodel import rulecheck as RC
    books, source = Counter(), Counter()
    priced = []
    for s in sides:
        now = book_prices(s, games, s["logged_at"])
        s["book"], s["book_from"] = fair(now)
        books.update(now.keys())
        if s["book"] is not None:
            source[s["book_from"]] += 1
            s["book_close"] = fair(book_prices(s, games, None))[0]
            priced.append(s)
    out = {"sides": len(sides), "in_leagues_read": sum(s["sport"] in LEAGUES for s in sides), "priced": len(priced),
           "price_from": dict(source), "books": dict(books.most_common()),
           "by_sport": dict(Counter(s["sport"] for s in priced).most_common())}
    out["polymarket_close_vs_book_close"] = None
    gaps = [100 * (s["close"] - s["book_close"]) for s in priced if s["book_close"] is not None]
    if gaps:
        out["polymarket_close_vs_book_close"] = {"n": len(gaps), "mean_pts": round(statistics.fmean(gaps), 2),
                                                 "mean_abs_pts": round(statistics.fmean(map(abs, gaps)), 2)}
    out["filled_by_book"] = {}
    for src in (SHARP, "median"):
        filled = [s for s in priced if s["fill"] and s["book_from"] == src]
        value, no_value = ([s for s in filled if (s["book"] > s["price"]) is v] for v in (True, False))
        out["filled_by_book"][src] = {
            "priced_under_book_fair": _clvs(value), "priced_at_or_over_it": _clvs(no_value),
            "t": RC.welch(*([s["close"] / s["price"] - 1 for s in x] for x in (value, no_value)))}
    # The rules with and without the cap, only on the sides a book priced, so that both judge the same bets.
    keep = [i for i, s in enumerate(sides) if s["book"] is not None]
    ks, kt = [sides[i] for i in keep], [tails[i] for i in keep]
    out["rules"] = {
        "as_they_are": RC.judge(ks, RC.replay(ks, kt, prm)),
        "capped_at_book": RC.judge(ks, RC.replay(ks, kt, prm, adjust=lambda s, r: capped(r, s["price"], s["book"], prm)))}
    return out


def log_sides(conn) -> tuple[list[dict], list[list], dict]:
    """The log's sides that can be judged (rulecheck's), with each market's question and line, their tails and the
    live settings."""
    from sbmodel import config, rulecheck as RC, rules as R
    sides = RC._sides(conn)[0]
    more = {r["token_id"]: r for r in conn.execute("SELECT token_id, question, line FROM paper_picks")}
    conn.commit()
    for s in sides:
        m = more[s["token_id"]]
        s.update(question=m["question"], line=None if m["line"] is None else float(m["line"]))
    wallets = sorted({d.get("wallet") for s in sides for d in (s["drivers"] or []) if d.get("wallet")})
    recs = RC.Records(conn, wallets, sides[0]["logged_at"] - timedelta(days=config.LOOKBACK_DAYS), sides[-1]["logged_at"])
    return sides, [RC._tails(s, recs) for s in sides], R.settings(conn)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("step", nargs="?", choices=["collect", "check"])
    ap.add_argument("--max-games", type=int)
    ap.add_argument("--shard")      # the workflow passes these to every study; this one runs whole
    ap.add_argument("--of")
    a = ap.parse_args()
    from psycopg.rows import dict_row

    from .common import connect_readonly
    conn = connect_readonly()
    conn.row_factory = dict_row
    sides, tails, prm = log_sides(conn)
    if a.step != "check":
        print("COLLECT " + json.dumps(collect(sides, a.max_games)))
    if a.step != "collect":
        out = study(sides, tails, prm, load(ODDS_DIR))
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "oddsportal.json").write_text(json.dumps(out, indent=2))
        print("ODDSPORTAL " + json.dumps(out))


if __name__ == "__main__":
    main()
