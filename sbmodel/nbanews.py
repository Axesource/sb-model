"""NBA injury news between a bettor's buy and now, from the league's official injury report (Hasan, Dec 23: "add
nbainjuries so we know if there was news and if there was we can skip the bet if there wasn't any news to drop the
price then we can take the bet").

The league posts its report as a PDF every 15 minutes: each team's players for that day's and the next day's games,
with a status (available, probable, questionable, doubtful, out) and a reason. The nbainjuries package names the file
of a given time and turns it into rows; it needs Java, and is installed by the workflow (requirements-nba.txt) apart
from the rest, so a scan runs without it. We download the file ourselves, with a time limit.

News is a change in a player's status, on either team, between the report in force when the bettor first bought this
side and the latest one. Someone not listed is available, and probable counts as available too: they were expected to
play either way. A changed reason with the same status is not a change. G League assignments are left out: those
players aren't in the plans anyway. A team that hadn't filed for this game when the bettor bought is compared with its
listing for its last game, so a player already out then isn't news.

The answer is one of three: news (the rules skip the side), no news (the price drop alone no longer stops it) or not
read (still a skip): no report in the last 75 minutes, a team that hasn't filed for the game, a status we don't know.
The report can trail the news: a drop in the minutes before a scan can be news that isn't on it yet.
"""
from __future__ import annotations

import logging
import re
import tempfile
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

log = logging.getLogger(__name__)

EASTERN = ZoneInfo("America/New_York")     # the reports' clock, and their game dates
STEP = timedelta(minutes=15)
FRESH = timedelta(minutes=75)              # the latest report must be at most this old
BACK = timedelta(hours=12)                 # how far back the report in force at a buy may have been posted
LAST_GAME_DAYS = 6                         # days looked back for a team's listing for its last game
STATUSES = ("available", "probable", "questionable", "doubtful", "out")
BUDGET_S = 180                             # reading time a run may spend; sides past it are not read


class NotRead(Exception):
    """Why the news can't be told, in words."""


def fetch(mark: datetime) -> list[dict] | None:
    """The report stamped `mark` (Eastern time, on the quarter hour) as the package's rows, or None if the league
    posted none then."""
    from nbainjuries import injury  # starts a Java machine, so only when a report is wanted
    url = injury.gen_url(mark)
    r = httpx.get(url, timeout=20, follow_redirects=True, headers={"User-Agent": "sb-model/0.1"})
    if r.status_code in (403, 404):        # the league's file server answers 403 for a file it doesn't have
        return None
    r.raise_for_status()
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / url.rsplit("/", 1)[1]).write_bytes(r.content)
        df = injury.get_reportdata(mark, local=True, localdir=tmp, return_df=True)
    return df.astype(object).where(df.notna(), None).to_dict("records")


def _squash(s) -> str:
    """Letters and digits only, so a lost space or full stop in the PDF's text doesn't make a new name."""
    return re.sub(r"[\W_]+", "", str(s or "")).casefold()


def _words(s) -> str:
    return " ".join(str(s or "").split()).casefold()


def listings(rows: list[dict]) -> dict[tuple[date, str], dict | None]:
    """(game date, team) -> {player: status} for each team on a report, or None for a team that hasn't filed."""
    out: dict[tuple[date, str], dict | None] = {}
    for r in rows:
        key = (datetime.strptime(str(r["Game Date"]).strip(), "%m/%d/%Y").date(), _words(r["Team"]))
        if _squash(r["Reason"]) == "notyetsubmitted":
            out.setdefault(key, None)
            continue
        players = out.get(key)
        if players is None:
            players = out[key] = {}
        name = " ".join(str(r["Player Name"] or "").split())
        if name and "gleague" not in _squash(r["Reason"]):
            players[name] = _squash(r["Current Status"])
    return out


def teams_of(event_title: str | None) -> list[str]:
    """The two teams in "Rockets vs. 76ers", as the title has them."""
    title = re.sub(r"\s*-\s*More Markets$", "", event_title or "")
    parts = [p.strip() for p in re.split(r"\s+(?:vs\.?|@)\s+", title)]
    return parts if len(parts) == 2 and all(parts) else []


def _shown(name: str) -> str:
    last, _, first = name.partition(",")
    return f"{first.strip()} {last.strip()}".strip()


def changes(then: dict, now: dict) -> list[str]:
    """Each player whose status differs between two listings of a team, in words."""
    out = []
    names = {_squash(p): p for p in [*then, *now]}
    was, is_ = ({_squash(p): s for p, s in side.items()} for side in (then, now))
    for k, name in sorted(names.items()):
        a, b = was.get(k, "available"), is_.get(k, "available")
        if a != b and {a, b} != {"available", "probable"}:
            out.append(f"{_shown(name)} {a} to {b}")
    return out


class Reports:
    """The league's reports, each read once in a run."""

    def __init__(self, fetch=fetch, budget_s: float = BUDGET_S):
        self._fetch, self._budget, self._spent = fetch, budget_s, 0.0
        self._seen: dict[datetime, dict | None] = {}

    def at(self, mark: datetime) -> dict | None:
        if mark not in self._seen:
            if self._spent > self._budget:
                raise NotRead("this run's time for reading reports ran out")
            started = time.monotonic()
            try:
                rows = self._fetch(mark)
                self._seen[mark] = None if rows is None else listings(rows)
            except Exception as e:
                log.warning("NBA injury report of %s: %s: %s", mark, type(e).__name__, e)
                raise NotRead("the NBA injury report couldn't be read") from e
            finally:
                self._spent += time.monotonic() - started
        return self._seen[mark]

    def latest(self, when: datetime, back: timedelta) -> tuple[datetime, dict] | None:
        """The last report posted by `when`, at most `back` before it."""
        mark = when.replace(minute=when.minute // 15 * 15, second=0, microsecond=0)
        while mark >= when - back:
            got = self.at(mark)
            if got:
                return mark, got
            mark -= STEP
        return None

    def _then(self, team: str, day: date, when: datetime) -> dict:
        """The team's listing when the bettor bought: for this game, or for its last one if it hadn't filed yet."""
        got = self.latest(when, BACK)
        for back in range(LAST_GAME_DAYS + 1):
            if back:                           # the last report of an earlier day
                got = self.latest(datetime.combine(when.date() - timedelta(days=back), datetime.max.time()), BACK)
            filed = {d: players for (d, t), players in (got[1] if got else {}).items()
                     if t == team and players is not None and d <= day}
            if filed:
                return filed[max(filed)]
        raise NotRead("no NBA injury report from when they bought")

    def news(self, event_title: str | None, game_start: float, since: float | None, now: float) -> dict:
        """{"news": True, False or None (not read), "why": in words} for one game since a buy. Times are epochs."""
        try:
            return self._news(event_title, game_start, since, now)
        except NotRead as e:
            return {"news": None, "why": str(e)}

    def _news(self, event_title, game_start, since, now) -> dict:
        start, bought, at = (None if t is None else datetime.fromtimestamp(t, EASTERN).replace(tzinfo=None)
                             for t in (game_start, since, now))
        teams = teams_of(event_title)
        if not teams or bought is None:
            raise NotRead("no teams in the event's name" if not teams else "no time for their first buy")
        got = self.latest(at, FRESH)
        if got is None:
            raise NotRead("no NBA injury report in the last 75 minutes")
        found = []
        for name in teams:
            listed = [t for d, t in got[1] if d == start.date() and f" {t}".endswith(f" {_words(name)}")]
            if len(listed) != 1:
                raise NotRead(f"{name} not on the NBA injury report")
            now_ = got[1][(start.date(), listed[0])]
            if now_ is None:
                raise NotRead(f"{name} haven't filed their NBA injury report yet")
            then = self._then(listed[0], start.date(), bought)
            unknown = {*now_.values(), *then.values()} - set(STATUSES)
            if unknown:
                raise NotRead(f"unknown status on the NBA injury report for {name}: {', '.join(sorted(unknown))}")
            found += [f"{c} ({name})" for c in changes(then, now_)]
        if found:
            more = f" and {len(found) - 3} more" if len(found) > 3 else ""
            return {"news": True, "why": "injury news since they bought: " + "; ".join(found[:3]) + more}
        return {"news": False, "why": "no injury news on either team since they bought"}


# ---- a look at what it says now --------------------------------------------------------------------------------

COMING_SQL = """
SELECT r.event_title, r.market_type, r.outcome, r.line, r.verdict, r.game_start, r.my_price / r.bettor_price - 1 AS gap,
       p.first_at, p.last_at
FROM rule_picks r JOIN sources s ON s.wallet = r.bettor_wallet JOIN tokens t ON t.token_id = r.token_id
JOIN picks p ON p.wallet_id = s.id AND p.token = t.id
WHERE r.sport = 'nba' AND r.game_start > now() AND (r.verdict = 'BET' OR r.check_code = 'price')
ORDER BY r.game_start, r.event_title, r.market_type, r.outcome
"""


def newscheck(conn) -> None:
    """Print, read-only, the latest report and the news since the bettor's first buy for each NBA side of a coming game
    that is a bet or that the price drop stopped."""
    rows = conn.execute(COMING_SQL).fetchall()
    conn.commit()
    reports, now = Reports(budget_s=600), time.time()
    at = datetime.fromtimestamp(now, EASTERN).replace(tzinfo=None)
    got = reports.latest(at, FRESH)
    print(f"now {at:%b %d %H:%M} ET, latest report {got[0]:%b %d %H:%M}" if got else f"now {at:%b %d %H:%M} ET, no report")
    for (day, team), players in sorted((got[1] if got else {}).items()):
        print(f"  {day} {team}: " + ("not filed" if players is None else
                                     ", ".join(f"{_shown(p)} {s}" for p, s in sorted(players.items())) or "nobody"))
    for r in rows:
        n = reports.news(r["event_title"], r["game_start"].timestamp(), r["first_at"], now)
        bought = datetime.fromtimestamp(r["first_at"], EASTERN) if r["first_at"] else None
        print(f"{r['event_title']} | {r['market_type']} {r['outcome']} {r['line'] if r['line'] is not None else ''} | "
              f"{r['verdict']}, my price {100 * r['gap']:+.1f}% from their entry | bought {bought:%b %d %H:%M} | "
              f"news {n['news']}: {n['why']}")
    print(f"{len(reports._seen)} report times looked at in {reports._spent:.0f} s")

    # How the log's NBA sides stopped by the price drop did, with and without news.
    from .rulecheck import _clv, _roi, drops_by_news
    for name, items in sorted(drops_by_news(conn, reports).items()):
        filled = [(s, r) for s, r in items if s["fill"]]
        line = f"{name}: {len(items)} sides, {len(filled)} filled"
        if filled:
            clv = [_clv(s) for s, _ in filled]
            conf = [r["confidence"] for _, r in filled if r["confidence"] is not None]
            line += (f", CLV {100 * sum(clv) / len(clv):+.2f}%, beat the close {100 * sum(c > 0 for c in clv) / len(clv):.0f}%"
                     f", confidence {sum(conf) / max(1, len(conf)):.0f}"
                     f", ROI {100 * sum(_roi(s) for s, _ in filled) / len(filled):+.1f}%")
        print(line)
        if name != "bet":
            for s, r in items:
                print(f"  {s['logged_at']:%b %d %H:%M} {s['event_title']} | {s['market_type']} {s['outcome']} | "
                      f"{100 * (s['price'] / r['entry'] - 1):+.1f}% | {'filled' if s['fill'] else 'not filled'} | "
                      f"CLV {100 * _clv(s):+.1f}% | {s['why']}")
    print(f"{len(reports._seen)} report times looked at in {reports._spent:.0f} s")
    raw = fetch(got[0])  # temporary: what the package's rows look like
    from collections import Counter
    print(Counter(str(r["Reason"]).split(" - ")[0] for r in raw), Counter(str(r["Current Status"]) for r in raw))
    print(sorted({str(r["Team"]) for r in raw}))
    for r in raw[:12]:
        print(r)
