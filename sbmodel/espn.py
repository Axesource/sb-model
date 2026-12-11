"""ESPN's public site API, for the games we log: the sportsbook line as ESPN shows it (DraftKings: the opening line
and the current one, only until the game starts), injuries, and each team's record and standing.

Only leagues ESPN covers are looked up; for anything else the pick simply has no book line, injuries or standings.
Every call is best effort: a failure leaves that part of the pick empty and never stops a run.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from datetime import datetime, timedelta, timezone

import httpx

log = logging.getLogger(__name__)

SITE = "https://site.api.espn.com/apis/site/v2/sports"

# Polymarket sport code -> (ESPN sport, ESPN league, extra scoreboard parameters). College scoreboards list only
# featured games unless asked for a whole division.
LEAGUES: dict[str, tuple[str, str, dict]] = {
    "nba": ("basketball", "nba", {}),
    "wnba": ("basketball", "wnba", {}),
    "cbb": ("basketball", "mens-college-basketball", {"groups": "50", "limit": "400"}),
    "cwbb": ("basketball", "womens-college-basketball", {"groups": "50", "limit": "400"}),
    "nfl": ("football", "nfl", {}),
    "cfb": ("football", "college-football", {"groups": "80", "limit": "400"}),
    "nhl": ("hockey", "nhl", {}),
    "mlb": ("baseball", "mlb", {}),
    "ufc": ("mma", "ufc", {}),
    "epl": ("soccer", "eng.1", {}), "elc": ("soccer", "eng.2", {}), "el1": ("soccer", "eng.3", {}),
    "el2": ("soccer", "eng.4", {}), "enl": ("soccer", "eng.5", {}), "efa": ("soccer", "eng.fa", {}),
    "wsl": ("soccer", "eng.w.1", {}),
    "lal": ("soccer", "esp.1", {}), "es2": ("soccer", "esp.2", {}), "cdr": ("soccer", "esp.copa_del_rey", {}),
    "sea": ("soccer", "ita.1", {}), "itsb": ("soccer", "ita.2", {}), "itc": ("soccer", "ita.coppa_italia", {}),
    "bun": ("soccer", "ger.1", {}), "bl2": ("soccer", "ger.2", {}), "bl3": ("soccer", "ger.3", {}),
    "dfb": ("soccer", "ger.dfb_pokal", {}),
    "fl1": ("soccer", "fra.1", {}), "fr2": ("soccer", "fra.2", {}),
    "ere": ("soccer", "ned.1", {}), "ned2": ("soccer", "ned.2", {}),
    "por": ("soccer", "por.1", {}), "scop": ("soccer", "sco.1", {}), "tur": ("soccer", "tur.1", {}),
    "bel1": ("soccer", "bel.1", {}), "sui": ("soccer", "sui.1", {}), "aut": ("soccer", "aut.1", {}),
    "den": ("soccer", "den.1", {}), "swe": ("soccer", "swe.1", {}), "nor": ("soccer", "nor.1", {}),
    "gre1": ("soccer", "gre.1", {}), "rus": ("soccer", "rus.1", {}), "pol": ("soccer", "pol.1", {}),
    "cze1": ("soccer", "cze.1", {}), "isr": ("soccer", "isr.1", {}), "spl": ("soccer", "ksa.1", {}),
    "ucl": ("soccer", "uefa.champions", {}), "uel": ("soccer", "uefa.europa", {}),
    "col": ("soccer", "uefa.europa.conf", {}),
    "mls": ("soccer", "usa.1", {}), "nwsl": ("soccer", "usa.nwsl", {}), "mex": ("soccer", "mex.1", {}),
    "bra": ("soccer", "bra.1", {}), "bra2": ("soccer", "bra.2", {}), "arg": ("soccer", "arg.1", {}),
    "col1": ("soccer", "col.1", {}), "chi1": ("soccer", "chi.1", {}), "per1": ("soccer", "per.1", {}),
    "ecu1": ("soccer", "ecu.1", {}), "uru1": ("soccer", "uru.1", {}), "par1": ("soccer", "par.1", {}),
    "bol1": ("soccer", "bol.1", {}), "ven1": ("soccer", "ven.1", {}),
    "lib": ("soccer", "conmebol.libertadores", {}), "sud": ("soccer", "conmebol.sudamericana", {}),
    "jap": ("soccer", "jpn.1", {}), "kor": ("soccer", "kor.1", {}), "aus": ("soccer", "aus.1", {}),
    "acle": ("soccer", "afc.champions", {}),
}
# ESPN keeps injury reports for these.
INJURY_SPORTS = {"nba", "wnba", "nfl", "nhl", "mlb"}
SERIOUS = ("out", "doubtful")  # statuses that count as injury news against a team

# Words that say nothing about which team it is.
STOP = {"fc", "cf", "sc", "ac", "afc", "cd", "ud", "sd", "ss", "us", "as", "rc", "club", "de", "del", "la", "el",
        "the", "calcio", "fk", "sk", "if", "bk", "vs", "and", "of", "w", "1"}


def fold(s: str) -> str:
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()


def tokens(name: str) -> set[str]:
    toks = re.findall(r"[a-z0-9]+", fold(name).replace("&", " and "))
    kept = {t for t in toks if t not in STOP}
    return kept or set(toks)


def name_score(ours: str, theirs: list[str]) -> float:
    """Share of the words in our name that are in any of ESPN's names for the team (0 to 1)."""
    a = tokens(ours)
    b = set().union(*(tokens(n) for n in theirs if n)) if theirs else set()
    return len(a & b) / len(a) if a and b else 0.0


def teams_of(title: str) -> list[str]:
    """The two sides named in a Polymarket game title: "Spurs vs. Celtics", "UFC 335: A vs. B (Bantamweight)",
    "Akron Zips vs. Ohio State Buckeyes (W)", "... - More Markets"."""
    t = re.sub(r"\s*-\s*More Markets$", "", title or "")
    if ": " in t.split(" vs")[0]:
        t = t.split(": ", 1)[1]
    t = re.sub(r"\s*\([^)]*\)\s*$", "", t)
    parts = re.split(r"\s+vs\.?\s+", t, maxsplit=1)
    return [p.strip() for p in parts] if len(parts) == 2 else []


def our_side(market_type: str | None, question: str | None, outcome: str | None) -> dict | None:
    """What our side backs: a team (or the field against it), a draw, or over / under the total."""
    out = (outcome or "").strip()
    q = question or ""
    if market_type == "totals" or out.lower() in ("over", "under"):
        return {"kind": "total", "over": out.lower() == "over"} if out.lower() in ("over", "under") else None
    if market_type == "both_teams_to_score":
        return None
    if out.lower() in ("yes", "no"):
        neg = out.lower() == "no"
        if re.search(r"\bdraw\b", q, re.I):
            return {"kind": "draw", "negate": neg}
        m = re.match(r"\s*Will (.+?) win\b", q, re.I)
        return {"kind": "team", "team": m.group(1).strip(), "negate": neg} if m else None
    return {"kind": "team", "team": out, "negate": False} if out else None


def american(v) -> float | None:
    if v is None:
        return None
    s = str(v).strip().upper()
    if s in ("EVEN", "EV"):
        return 100.0
    try:
        x = float(s.replace("+", ""))
    except ValueError:
        return None
    return x if abs(x) >= 100 else None


def implied(odds: float | None) -> float | None:
    if odds is None:
        return None
    return -odds / (-odds + 100) if odds < 0 else 100 / (odds + 100)


def no_vig(ml: dict) -> dict:
    """Moneyline odds per outcome (home, away, maybe draw) -> chances without the book's margin."""
    raw = {k: implied(v) for k, v in (ml or {}).items() if implied(v) is not None}
    if len(raw) < 2 or ("draw" in ml and ml.get("draw") is not None and "draw" not in raw):
        return {}
    total = sum(raw.values())
    return {k: v / total for k, v in raw.items()}


def _line(v) -> float | None:
    if v is None:
        return None
    m = re.search(r"[-+]?\d+(?:\.\d+)?", str(v))
    return float(m.group()) if m else None


def parse_odds(item: dict) -> dict:
    """ESPN's odds entry -> {"provider", "open": stage, "now": stage}; a stage has moneylines (home / away /
    draw), each team's spread and the total."""
    out = {"provider": ((item.get("provider") or {}).get("name"))}
    ml = item.get("moneyline") or {}
    ps = item.get("pointSpread") or {}
    tot = item.get("total") or {}
    for phase, key in (("open", "open"), ("now", "close")):
        stage = {"ml": {}, "spread": {}, "total": None}
        for side in ("home", "away", "draw"):
            v = american(((ml.get(side) or {}).get(key) or {}).get("odds"))
            if v is not None:
                stage["ml"][side] = v
            sp = _line(((ps.get(side) or {}).get(key) or {}).get("line"))
            if sp is not None:
                stage["spread"][side] = sp
        stage["total"] = _line(((tot.get("over") or {}).get(key) or {}).get("line"))
        stage["over"] = american(((tot.get("over") or {}).get(key) or {}).get("odds"))
        stage["under"] = american(((tot.get("under") or {}).get(key) or {}).get("odds"))
        out[phase] = stage
    now = out["now"]
    # Older layout: current numbers only.
    if not now["ml"]:
        for side in ("home", "away"):
            v = american(((item.get(f"{side}TeamOdds") or {}).get("moneyLine")))
            if v is not None:
                now["ml"][side] = v
        d = american(((item.get("drawOdds") or {}).get("moneyLine")))
        if d is not None:
            now["ml"]["draw"] = d
    if now["total"] is None and item.get("overUnder") is not None:
        now["total"] = _line(item.get("overUnder"))
    return out


def side_prob(stage: dict | None, side: dict | None, home_away: str | None) -> float | None:
    """Our side's no-vig chance at one stage of the book (team or draw sides only)."""
    if not stage or not side:
        return None
    p = no_vig(stage.get("ml") or {})
    if side["kind"] == "team" and home_away in ("home", "away") and home_away in p:
        v = p[home_away]
    elif side["kind"] == "draw" and "draw" in p:
        v = p["draw"]
    else:
        return None
    return 1 - v if side.get("negate") else v


def move(a: dict | None, b: dict | None, side: dict | None, home_away: str | None) -> str:
    """How the book moved from stage a to stage b, for our side: agree (toward us), disagree (away) or none."""
    if not a or not b or not side:
        return "none"
    if side["kind"] == "total":
        ta, tb = a.get("total"), b.get("total")
        if ta is not None and tb is not None and abs(tb - ta) >= 0.5:
            up = tb > ta
            return "agree" if up == side["over"] else "disagree"
        if ta is not None and tb is not None and ta != tb:
            return "none"  # moved less than half a point
        # Same line: compare the price of the over.
        oa, ob = no_vig({"o": a.get("over"), "u": a.get("under")}), no_vig({"o": b.get("over"), "u": b.get("under")})
        if oa and ob and abs(ob["o"] - oa["o"]) >= 0.02:
            return "agree" if (ob["o"] > oa["o"]) == side["over"] else "disagree"
        return "none"
    pa, pb = side_prob(a, side, home_away), side_prob(b, side, home_away)
    if pa is not None and pb is not None:
        if abs(pb - pa) >= 0.01:
            return "agree" if pb > pa else "disagree"
        return "none"
    if side["kind"] == "team" and home_away:
        la, lb = (a.get("spread") or {}).get(home_away), (b.get("spread") or {}).get(home_away)
        if la is not None and lb is not None and abs(lb - la) >= 0.5:
            toward = lb < la  # a bigger favourite (or a smaller underdog) means the book moved to that team
            return "agree" if toward != bool(side.get("negate")) else "disagree"
    return "none"


def describe_stage(stage: dict | None, side: dict | None, home_away: str | None) -> str | None:
    if not stage:
        return None
    if side and side["kind"] == "total":
        return f"{stage['total']:g}" if stage.get("total") is not None else None
    p = side_prob(stage, side, home_away)
    if p is not None:
        return f"{100 * p:.0f}%"
    sp = (stage.get("spread") or {}).get(home_away or "")
    return f"{sp:+g}" if sp is not None else None


class Espn:
    def __init__(self, http: httpx.Client | None = None):
        self.http = http or httpx.Client(timeout=20, headers={"User-Agent": "sb-model/0.1"})
        self._boards: dict[tuple, list] = {}
        self._injuries: dict[str, dict] = {}
        self._standing: dict[tuple, str | None] = {}
        self.calls = 0

    def _get(self, url: str, params: dict | None = None):
        self.calls += 1
        try:
            r = self.http.get(url, params=params)
            if r.status_code != 200:
                log.info("espn %s: HTTP %s", url, r.status_code)
                return None
            return r.json()
        except Exception as e:  # best effort
            log.warning("espn %s: %s", url, e)
            return None

    def scoreboard(self, code: str, day: str) -> list[dict]:
        key = (code, day)
        if key not in self._boards:
            sport, league, extra = LEAGUES[code]
            body = self._get(f"{SITE}/{sport}/{league}/scoreboard", {"dates": day, **extra}) or {}
            self._boards[key] = body.get("events") or []
        return self._boards[key]

    def find_game(self, code: str | None, title: str, game_start: datetime) -> dict | None:
        """The ESPN event for a Polymarket game: both teams' names match and it starts within 3 hours."""
        if code not in LEAGUES:
            return None
        names = teams_of(title)
        if len(names) != 2:
            return None
        days = sorted({(game_start - timedelta(hours=5)).strftime("%Y%m%d"), game_start.strftime("%Y%m%d")})
        best, best_key = None, None
        for day in days:
            for ev in self.scoreboard(code, day):
                comp = (ev.get("competitions") or [{}])[0]
                cs = comp.get("competitors") or []
                if len(cs) != 2:
                    continue
                try:
                    start = datetime.fromisoformat((comp.get("date") or ev.get("date")).replace("Z", "+00:00"))
                except (AttributeError, ValueError):
                    continue
                gap = abs((start - game_start).total_seconds())
                if gap > 3 * 3600:
                    continue
                vs = [team_names(c) for c in cs]
                straight = min(name_score(names[0], vs[0]), name_score(names[1], vs[1]))
                swapped = min(name_score(names[0], vs[1]), name_score(names[1], vs[0]))
                score = max(straight, swapped)
                if score < 0.5:
                    continue
                key = (score, -gap)
                if best_key is None or key > best_key:
                    best, best_key = (ev, comp, cs), key
        if not best:
            return None
        ev, comp, cs = best
        teams = []
        for c in cs:
            t = c.get("team") or c.get("athlete") or {}
            rec = next((r.get("summary") for r in (c.get("records") or []) if r.get("summary")), None)
            teams.append({"id": str(t.get("id") or c.get("id") or ""), "name": t.get("displayName") or t.get("name"),
                          "names": team_names(c), "home_away": c.get("homeAway"), "record": rec})
        odds = comp.get("odds") or []
        notes = [n.get("headline") for n in (comp.get("notes") or []) if n.get("headline")]
        return {"league": code, "event_id": str(ev.get("id")), "start": comp.get("date") or ev.get("date"),
                "teams": teams, "odds": parse_odds(odds[0]) if odds else None, "notes": notes,
                "season_type": ((ev.get("season") or {}).get("type"))}

    def injuries(self, code: str) -> dict:
        """team id -> [{player, status, date, comment}] for Out / Doubtful / Questionable / Day-To-Day."""
        if code not in INJURY_SPORTS:
            return {}
        if code not in self._injuries:
            sport, league, _ = LEAGUES[code]
            body = self._get(f"{SITE}/{sport}/{league}/injuries") or {}
            out = {}
            for team in body.get("injuries") or []:
                rows = []
                for i in team.get("injuries") or []:
                    status = (i.get("status") or "").strip()
                    if status.lower() in ("active", ""):
                        continue
                    rows.append({"player": ((i.get("athlete") or {}).get("displayName")), "status": status,
                                 "date": i.get("date"), "comment": (i.get("shortComment") or "")[:160]})
                out[str(team.get("id"))] = rows
            self._injuries[code] = out
        return self._injuries[code]

    def standing(self, code: str, team_id: str) -> str | None:
        key = (code, team_id)
        if key not in self._standing:
            sport, league, _ = LEAGUES[code]
            body = self._get(f"{SITE}/{sport}/{league}/teams/{team_id}") or {}
            self._standing[key] = ((body.get("team") or {}).get("standingSummary")) or None
        return self._standing[key]


def team_names(c: dict) -> list[str]:
    t = c.get("team") or c.get("athlete") or {}
    return [n for n in (t.get("displayName"), t.get("shortDisplayName"), t.get("name"), t.get("location"),
                        t.get("nickname"), t.get("fullName")) if n]


def our_team(game: dict, side: dict | None) -> dict | None:
    """The ESPN team our side is on (for a team side; the team named, even when we back the field against it)."""
    if not game or not side or side["kind"] != "team":
        return None
    scored = sorted(((name_score(side["team"], t["names"]), i) for i, t in enumerate(game["teams"])), reverse=True)
    if not scored or scored[0][0] < 0.5 or (len(scored) > 1 and scored[1][0] == scored[0][0]):
        return None
    return game["teams"][scored[0][1]]


def injury_news(injuries: dict, game: dict, side: dict | None, since: datetime | None, until: datetime) -> dict:
    """Out / Doubtful reports dated after the wallets bet and before the start, per team, and what they say about
    our side: agree (the other team lost more), disagree (ours did) or none."""
    out = {"teams": [], "view": "none"}
    if not game:
        return out
    ours = our_team(game, side)
    counts = {}
    for t in game["teams"]:
        news = []
        for i in injuries.get(t["id"], []):
            try:
                at = datetime.fromisoformat((i.get("date") or "").replace("Z", "+00:00"))
            except ValueError:
                continue
            if i["status"].lower() in SERIOUS and (since is None or at > since) and at < until:
                news.append({**i})
        counts[t["id"]] = len(news)
        out["teams"].append({"team": t["name"], "ours": bool(ours and ours["id"] == t["id"]), "news": news})
    if ours and len(counts) == 2:
        theirs = next(v for k, v in counts.items() if k != ours["id"])
        mine = counts[ours["id"]]
        if mine != theirs:
            agree = theirs > mine
            out["view"] = "agree" if agree != bool(side.get("negate")) else "disagree"
    return out


def stakes_text(espn: "Espn", game: dict) -> str | None:
    """What's at stake: the game's billing (a cup round, a playoff game) and each team's record and standing."""
    if not game:
        return None
    parts = []
    for t in game["teams"]:
        bits = [b for b in (t.get("record"), espn.standing(game["league"], t["id"]) if t["id"] else None) if b]
        parts.append(f"{t['name']} ({', '.join(bits)})" if bits else t["name"])
    text = " vs ".join(parts)
    lead = "; ".join(game.get("notes") or [])
    if game.get("season_type") == 3 and "playoff" not in lead.lower():
        lead = (lead + "; " if lead else "") + "postseason"
    return f"{lead}. {text}" if lead else text


def now_utc() -> datetime:
    return datetime.now(timezone.utc)
