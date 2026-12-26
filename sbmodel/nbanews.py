"""NBA injury news between a bettor's buy and now, from the league's official injury report (Hasan, Dec 23: "add
nbainjuries so we know if there was news and if there was we can skip the bet if there wasn't any news to drop the
price then we can take the bet"), and between a resting buy going in and now, while it hasn't filled ("yes apply that
same rule to buys that haven't filled yet"). sbmodel/rules.py asks, and acts on the answer.

The league posts its report as a PDF every 15 minutes: each team's players for that day's and the next day's games,
with a status (available, probable, questionable, doubtful, out) and a reason. The nbainjuries package names the file
of a given time and turns it into rows; it needs Java, and is installed by the workflow (requirements-nba.txt) apart
from the rest, so a scan runs without it. We download the file ourselves, with a time limit.

News is a change in a player's status, on either team, between the report in force then (when the bettor first bought
this side, or when our buy went in) and the latest one. Someone not listed is available, and probable counts as
available too: they were expected to play either way. A changed reason with the same status is not a change. G League
assignments are left out: those players aren't in the plans anyway. A team that hadn't filed for this game by then is
compared with its listing for its last game, so a player already out isn't news.

Only news against the bet counts (Hasan, Dec 26: "don't cancel bets for injury news that is in our favour like curry
being available"). For a team's moneyline or spread, news in its favour is one of its own players likelier to play, or
one of the other team's less likely. For a total, players going out favour the under and players coming back the over.
Where some of it helps and some hurts, it is news.

The answer is one of three: news (a dropped alert is a skip, an unfilled buy is cancelled), no news, or none but the
kind that helps (the price drop alone no longer stops an alert, and a buy stays), or not read (a dropped alert is still
a skip, and a buy stays until the next look): no report in the last 75 minutes, a team that hasn't filed for the game, a
status we don't know. The report can trail the news: a drop in the minutes before a scan can be news that isn't on it
yet.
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
STATUSES = {"available": 0, "probable": 0, "questionable": 1, "doubtful": 2, "out": 3}    # higher: less likely to play
BUDGET_S = 180                             # reading time a run may spend; sides past it are not read


class NotRead(Exception):
    """Why the news can't be told, in words."""


def fetch(mark: datetime) -> list[dict] | None:
    """The report stamped `mark` (Eastern time, on the quarter hour) as the package's rows, or None if the league
    posted none then."""
    from nbainjuries import injury  # starts a Java machine, so only when a report is wanted
    url = injury.gen_url(mark)
    r = httpx.get(url, timeout=20, follow_redirects=True, headers={"User-Agent": "sb-model/0.1"})
    if r.status_code in (403, 404):        # no such file: a store like the league's may answer either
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


def changes(then: dict, now: dict) -> list[tuple[str, bool]]:
    """Each player whose status differs between two listings of a team: (the change in words, likelier to play now)."""
    out = []
    names = {_squash(p): p for p in [*then, *now]}
    was, is_ = ({_squash(p): s for p, s in side.items()} for side in (then, now))
    for k, name in sorted(names.items()):
        a, b = was.get(k, "available"), is_.get(k, "available")
        if STATUSES[a] != STATUSES[b]:
            out.append((f"{_shown(name)} {a} to {b}", STATUSES[b] < STATUSES[a]))
    return out


def helps(side: str | None, teams: list[str], team: str, likelier: bool) -> bool:
    """Whether a player of team being likelier (or less likely) to play helps a bet on side: a team, Over or Under. News
    can't help a side we don't know."""
    side = _words(side)
    if side in ("over", "under"):
        return likelier == (side == "over")
    return side in map(_words, teams) and likelier == (_words(team) == side)


class Reports:
    """The league's reports, each read once in a run."""

    def __init__(self, fetch=fetch, budget_s: float = BUDGET_S):
        self._fetch, self._budget, self._spent = fetch, budget_s, 0.0
        self._seen: dict[datetime, dict | NotRead | None] = {}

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
                self._seen[mark] = NotRead("the NBA injury report couldn't be read")
            self._spent += time.monotonic() - started
        got = self._seen[mark]
        if isinstance(got, NotRead):
            raise got
        return got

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
        """The team's listing in force then: for this game, or for its last one if it hadn't filed yet."""
        got = self.latest(when, BACK)
        for back in range(LAST_GAME_DAYS + 1):
            if back:                           # the last report of an earlier day
                got = self.latest(datetime.combine(when.date() - timedelta(days=back), datetime.max.time()), BACK)
            filed = {d: players for (d, t), players in (got[1] if got else {}).items()
                     if t == team and players is not None and d <= day}
            if filed:
                return filed[max(filed)]
        raise NotRead("no NBA injury report from back then")

    def news(self, event_title: str | None, game_start: float, since: float | None, now: float,
             side: str | None = None) -> dict:
        """{"news": True, False or None (not read), "what": the changes or why it wasn't read, in words} for a bet on one
        side of a game (a team, Over or Under), since a time (a bettor's first buy, or our own). False with "helps" True:
        there is news, and all of it in the bet's favour. Times are epochs."""
        try:
            return self._news(event_title, game_start, since, now, side)
        except NotRead as e:
            return {"news": None, "what": str(e)}

    def _news(self, event_title, game_start, since, now, side) -> dict:
        start, then_at, at = (None if t is None else datetime.fromtimestamp(t, EASTERN).replace(tzinfo=None)
                              for t in (game_start, since, now))
        teams = teams_of(event_title)
        if not teams or then_at is None:
            raise NotRead("no teams in the event's name" if not teams else "no time to look back to")
        got = self.latest(at, FRESH)
        if got is None:
            raise NotRead("no NBA injury report in the last 75 minutes")
        against, good = [], []
        for name in teams:
            listed = [t for d, t in got[1] if d == start.date() and f" {t}".endswith(f" {_words(name)}")]
            if len(listed) != 1:
                raise NotRead(f"{name} not on the NBA injury report")
            now_ = got[1][(start.date(), listed[0])]
            if now_ is None:
                raise NotRead(f"{name} haven't filed their NBA injury report yet")
            then = self._then(listed[0], start.date(), then_at)
            unknown = {*now_.values(), *then.values()} - STATUSES.keys()
            if unknown:
                raise NotRead(f"unknown status on the NBA injury report for {name}: {', '.join(sorted(unknown))}")
            for what, likelier in changes(then, now_):
                (good if helps(side, teams, name, likelier) else against).append(f"{what} ({name})")
        found = against or good
        if not found:
            return {"news": False, "what": "no change on either team"}
        what = "; ".join(found[:3]) + (f" and {len(found) - 3} more" if len(found) > 3 else "")
        return {"news": True, "what": what} if against else {"news": False, "what": what, "helps": True}


# ---- a look at what it says now --------------------------------------------------------------------------------

COMING_SQL = """
SELECT r.token_id, r.condition_id, r.event_title, r.market_type, r.outcome, r.line, r.verdict, r.check_code, r.filled,
       r.game_start, r.decided_at, r.my_price, r.my_price / r.bettor_price - 1 AS gap, p.first_at
FROM rule_picks r JOIN sources s ON s.wallet = r.bettor_wallet JOIN tokens t ON t.token_id = r.token_id
JOIN picks p ON p.wallet_id = s.id AND p.token = t.id
WHERE r.sport = 'nba' AND r.game_start > now() AND (r.verdict = 'BET' OR r.check_code = 'price')
ORDER BY r.game_start, r.event_title, r.market_type, r.outcome
"""


def newscheck(conn, client) -> None:
    """Print, read-only: the latest report; the news for each NBA side of a coming game that is a bet or that the price
    drop stopped, since the bettor's first buy, and for a buy still waiting to fill since it went in; and how the
    log's price drops did with news and without."""
    rows = conn.execute(COMING_SQL).fetchall()
    conn.commit()
    reports, now = Reports(budget_s=600), time.time()
    at = datetime.fromtimestamp(now, EASTERN).replace(tzinfo=None)
    got = reports.latest(at, FRESH)
    print(f"now {at:%b %d %H:%M} ET, latest report {got[0]:%b %d %H:%M}" if got else f"now {at:%b %d %H:%M} ET, no report")
    for (day, team), players in sorted((got[1] if got else {}).items()):
        print(f"  {day} {team}: " + ("not filed" if players is None else
                                     ", ".join(f"{_shown(p)} {s}" for p, s in sorted(players.items())) or "nobody"))
    from .rules import filled_yet
    for r in rows:
        n = reports.news(r["event_title"], r["game_start"].timestamp(), r["first_at"], now, r["outcome"])
        bought = datetime.fromtimestamp(r["first_at"], EASTERN) if r["first_at"] else None
        print(f"{r['event_title']} | {r['market_type']} {r['outcome']} {r['line'] if r['line'] is not None else ''} | "
              f"{r['verdict']} {r['check_code']}, my price {100 * r['gap']:+.1f}% from their entry | "
              f"they bought {bought:%b %d %H:%M} | news {n['news']}{' (it helps)' if n.get('helps') else ''}: {n['what']}")
        if r["verdict"] == "BET" and r["check_code"] != "cancelled":
            n = reports.news(r["event_title"], r["game_start"].timestamp(), r["decided_at"].timestamp(), now, r["outcome"])
            filled = r["filled"] if r["filled"] is not None else filled_yet(conn, client, r)
            print(f"    our buy went in {r['decided_at'].astimezone(EASTERN):%b %d %H:%M} | "
                  f"{ {True: 'filled', False: 'not filled', None: 'fill not read'}[filled]} | "
                  f"news {n['news']}{' (it helps)' if n.get('helps') else ''}: {n['what']}")

    # The log's NBA sides the price drop stopped, by the news since the bettor bought, beside those the rules bet.
    from .rulecheck import _clv, drops_by_news
    for name, items in sorted(drops_by_news(conn, reports).items()):
        filled = [(s, r) for s, r in items if s["fill"]]
        line = f"{name}: {len(items)} sides, {len(filled)} filled"
        if filled:
            clv = [_clv(s) for s, _ in filled]
            conf = [r["confidence"] for _, r in filled if r["confidence"] is not None]
            line += f", CLV {100 * sum(clv) / len(clv):+.2f}%, {sum(c > 0 for c in clv)} beat the close"
            line += f", confidence {sum(conf) / len(conf):.0f}" if conf else ""
        print(line)
        for s, r in items if name != "bet" else []:
            print(f"  {s['logged_at']:%b %d %H:%M} {s['event_title']} | {s['market_type']} {s['outcome']} | "
                  f"{100 * (s['price'] / r['entry'] - 1):+.1f}% | {'filled' if s['fill'] else 'not filled'} | "
                  f"CLV {100 * _clv(s):+.1f}% | {s['what']}")
    print(f"{len(reports._seen)} report times looked at in {reports._spent:.0f} s")
