"""Sigorum's view of a game, read from its public match pages (sigorum.com/match/..., listed in its sitemap and open
to crawlers in its robots.txt): its published pick, or before it publishes one, the side its proven bettors' money
is on.

Sigorum is built from Polymarket data: its pages price picks in cents, and its robots.txt fences off Polymarket's
own API paths (/gamma/, /clob/, /data/). So it is not an independent check on our wallets; we log it to compare.
A handful of pages per run, with a plain user agent.
"""
from __future__ import annotations

import html
import logging
import re
import time
from datetime import datetime, timedelta

import httpx

from .espn import fold, teams_of, tokens

log = logging.getLogger(__name__)

BASE = "https://sigorum.com"
SITEMAP = BASE + "/sitemap-matches.xml"
MATCH = re.compile(r"/match/([a-z0-9-]+?)-(\d{4}-\d{2}-\d{2})(?:-[a-z0-9-]+)?/?$")


def slug_words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", fold(s))


def text(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment or ""))).strip()


def _num(s: str | None) -> float | None:
    try:
        return float(s.replace(",", "")) if s else None
    except ValueError:
        return None


def parse_page(page: str) -> dict:
    """The facts on a match page: a published pick (side, price, sharp money, published time, result) or the side
    the sharp money is on when nothing is published yet."""
    h1 = text((re.search(r"<h1[^>]*>(.*?)</h1>", page, re.S) or [None, ""])[1])
    lead = text((re.search(r'<p class="lead">(.*?)</p>', page, re.S) or [None, ""])[1])
    out: dict = {"headline": h1[:200]}
    m = re.search(r"Sigorum picked (.+?) in .+? at a price of ([\d.]+)¢(?:, decimal odds ([\d.]+))?", lead)
    if m:
        out.update(published=True, side=m.group(1).strip(), price=_num(m.group(2)) / 100 if m.group(2) else None,
                   odds=_num(m.group(3)))
        s = re.search(r"\$([\d,]+) of sharp money on this side", lead)
        out["sharp_usd"] = _num(s.group(1)) if s else None
    else:
        s = re.search(r"\$([\d,]+) of sharp money on (.+?), (\d+)% of their money on this market"
                      r"(?:, at odds of ([\d.]+))?", lead)
        out["published"] = False
        if s:
            out.update(side=s.group(2).strip(), sharp_usd=_num(s.group(1)), sharp_pct=_num(s.group(3)),
                       odds=_num(s.group(4)))
    for label, key in (("Market", "market"), ("Published", "published_at"), ("Start", "start")):
        r = re.search(rf"<tr><td>{label}</td><td>(.*?)</td></tr>", page, re.S)
        if r:
            out[key] = text(r.group(1))
    r = re.search(r"Final: pick (won|lost|pushed|void|refunded)", page)
    if r:
        out["result"] = r.group(1)
    r = re.search(r"From the scan at ([\d-]+ [\d:]+ UTC)", page)
    if r:
        out["scan_at"] = r.group(1)
    return out


def side_of(side_text: str | None, names: list[str]) -> dict | None:
    """Sigorum's side as ours: "BC Dubai -1.5" (a team), "Udinese Calcio or draw" (the field against the other
    team), "Over 4.5" / "Under 4.5" (the total), "Draw"."""
    if not side_text:
        return None
    t = side_text.strip()
    low = t.lower()
    if low.startswith("over") or low.startswith("under"):
        return {"kind": "total", "over": low.startswith("over")}
    if low == "draw":
        return {"kind": "draw", "negate": False}
    best = None
    for i, n in enumerate(names):
        a, b = tokens(n), tokens(t)
        score = len(a & b) / len(a) if a else 0
        if score >= 0.5 and (best is None or score > best[0]):
            best = (score, i)
    if best is None:
        return None
    team = names[best[1]]
    if re.search(r"\bor draw\b", low) and len(names) == 2:
        return {"kind": "team", "team": names[1 - best[1]], "negate": True}
    return {"kind": "team", "team": team, "negate": False}


def agreement(ours: dict | None, theirs: dict | None) -> str:
    """agree / disagree / none between two sides of the same game."""
    if not ours or not theirs or ours["kind"] != theirs["kind"]:
        return "none"
    if ours["kind"] == "total":
        return "agree" if ours["over"] == theirs["over"] else "disagree"
    if ours["kind"] == "draw":
        return "agree" if ours["negate"] == theirs["negate"] else "disagree"
    same_team = set(tokens(ours["team"])) == set(tokens(theirs["team"]))
    if same_team:
        return "agree" if ours["negate"] == theirs["negate"] else "disagree"
    if ours["negate"] and theirs["negate"]:
        return "none"  # each against a different team: both include the draw
    return "agree" if ours["negate"] != theirs["negate"] else "disagree"


class Sigorum:
    def __init__(self, http: httpx.Client | None = None):
        self.http = http or httpx.Client(timeout=20, headers={"User-Agent": "sb-model/0.1"},
                                         follow_redirects=True)
        self._sitemap: list[tuple[list[str], str, str]] | None = None
        self.calls = 0
        self.pause = 0.5 if http is None else 0.0

    def _get(self, url: str) -> str | None:
        if self.calls:
            time.sleep(self.pause)  # a few pages a run, spaced out
        self.calls += 1
        try:
            r = self.http.get(url)
            if r.status_code != 200:
                log.info("sigorum %s: HTTP %s", url, r.status_code)
                return None
            return r.text
        except Exception as e:  # best effort
            log.warning("sigorum %s: %s", url, e)
            return None

    def sitemap(self) -> list[tuple[list[str], str, str]]:
        """(slug words, date, url) for every match page."""
        if self._sitemap is None:
            body = self._get(SITEMAP) or ""
            out = []
            for loc in re.findall(r"<loc>(.*?)</loc>", body):
                m = MATCH.search(loc.strip())
                if m:
                    out.append((m.group(1).split("-"), m.group(2), loc.strip()))
            self._sitemap = out
        return self._sitemap

    def find(self, title: str, game_start: datetime) -> str | None:
        """The match page for a Polymarket game: Sigorum names games as Polymarket does, dated by the UTC start."""
        names = teams_of(title)
        if len(names) != 2:
            return None
        want = slug_words(" ".join(names))
        days = {(game_start + timedelta(days=d)).strftime("%Y-%m-%d") for d in (0, -1, 1)}
        best = None
        for words, day, url in self.sitemap():
            if day not in days:
                continue
            inter = len(set(want) & set(words))
            score = inter / max(len(set(want)), 1)
            # Sigorum adds a weight class or round after the names: only the words it has in common count.
            if score >= 0.8 and (best is None or (score, day == game_start.strftime("%Y-%m-%d")) > best[0]):
                best = ((score, day == game_start.strftime("%Y-%m-%d")), url)
        return best[1] if best else None

    def view(self, title: str, game_start: datetime) -> dict | None:
        url = self.find(title, game_start)
        if not url:
            return None
        page = self._get(url)
        if not page:
            return None
        out = parse_page(page)
        out["url"] = url
        return out
