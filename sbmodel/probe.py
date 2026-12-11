"""One-off look at the outside sources the grading uses (ESPN scoreboards, odds, injuries and teams; Sigorum match
pages), to check their layout from a GitHub runner. Reads nothing from the database and writes nothing."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

import httpx

ESPN = "https://site.api.espn.com/apis/site/v2/sports"
CORE = "https://sports.core.api.espn.com/v2/sports"
UA = {"User-Agent": "sb-model/0.1"}


def show(label, obj, n=1500):
    text = obj if isinstance(obj, str) else json.dumps(obj, default=str)
    print(f"--- {label} ({len(text)} chars)\n{text[:n]}", flush=True)


def keys(obj, depth=0, max_depth=3, prefix=""):
    """Key outline of a JSON value, lists shown by their first item."""
    out = []
    if depth > max_depth:
        return out
    if isinstance(obj, dict):
        for k, v in obj.items():
            kind = type(v).__name__
            out.append(f"{prefix}{k}: {kind}" + (f" = {str(v)[:60]}" if not isinstance(v, (dict, list)) else ""))
            out += keys(v, depth + 1, max_depth, prefix + "  ")
    elif isinstance(obj, list) and obj:
        out.append(f"{prefix}[0 of {len(obj)}]")
        out += keys(obj[0], depth + 1, max_depth, prefix + "  ")
    return out


def run() -> None:
    http = httpx.Client(timeout=30, headers=UA, follow_redirects=True)
    today = datetime.now(timezone.utc)
    for path in ("basketball/nba", "football/nfl", "hockey/nhl", "soccer/eng.1",
                 "basketball/mens-college-basketball"):
        for day in (today - timedelta(days=1), today):
            params = {"dates": day.strftime("%Y%m%d")}
            if "college" in path:
                params.update(groups="50", limit="400")
            try:
                r = http.get(f"{ESPN}/{path}/scoreboard", params=params)
                data = r.json()
            except Exception as e:
                print(f"--- {path} {params}: {e}")
                continue
            events = data.get("events") or []
            print(f"=== {path} {params['dates']}: HTTP {r.status_code}, {len(events)} events", flush=True)
            if not events:
                continue
            ev = events[0]
            comp = (ev.get("competitions") or [{}])[0]
            show("event outline", "\n".join(keys(ev, max_depth=2)), 2500)
            show("competitor[0]", (comp.get("competitors") or [{}])[0], 2500)
            show("odds", comp.get("odds"), 4000)
            show("status", comp.get("status") or ev.get("status"), 600)
            if path == "basketball/nba" and day is today:
                ev_id = ev.get("id")
                try:
                    core = http.get(f"{CORE}/basketball/leagues/nba/events/{ev_id}/competitions/{ev_id}/odds").json()
                    show("core odds", core, 3000)
                    items = core.get("items") or []
                    if items and items[0].get("$ref"):
                        show("core odds item 0", http.get(items[0]["$ref"]).json(), 4000)
                except Exception as e:
                    print("core odds:", e)
                team_id = ((comp.get("competitors") or [{}])[0].get("team") or {}).get("id")
                try:
                    team = http.get(f"{ESPN}/basketball/nba/teams/{team_id}").json()
                    show("team outline", "\n".join(keys(team, max_depth=2)), 2500)
                    show("team.standingSummary", (team.get("team") or {}).get("standingSummary"), 300)
                    show("team.record", (team.get("team") or {}).get("record"), 1200)
                except Exception as e:
                    print("team:", e)
    for path in ("basketball/nba", "football/nfl", "hockey/nhl"):
        try:
            inj = http.get(f"{ESPN}/{path}/injuries").json()
            show(f"injuries {path} outline", "\n".join(keys(inj, max_depth=4)), 3000)
            teams = inj.get("injuries") or []
            if teams:
                show(f"injuries {path} team 0", teams[0], 2500)
        except Exception as e:
            print("injuries:", e)

    # Sigorum: robots.txt allows /match/ pages and the sitemaps.
    try:
        sm = http.get("https://sigorum.com/sitemap-matches.xml").text
        urls = re.findall(r"<loc>([^<]+)</loc>\s*(?:<lastmod>([^<]+)</lastmod>)?", sm)
        print(f"=== sigorum sitemap: {len(urls)} urls; last 8 by lastmod:")
        for u, lm in sorted(urls, key=lambda x: x[1] or "")[-8:]:
            print("  ", lm, u)
        recent = [u for u, lm in sorted(urls, key=lambda x: x[1] or "")[-3:]]
    except Exception as e:
        print("sigorum sitemap:", e)
        recent = []
    for url in ["https://sigorum.com/match/virtus-bologna-vs-bc-dubai-2026-11-06/"] + recent:
        try:
            r = http.get(url)
            html = r.text
            print(f"=== sigorum page {url}: HTTP {r.status_code}, {len(html)} chars")
            for m in re.finditer(r'<script[^>]*type="application/(?:ld\+)?json"[^>]*>(.*?)</script>', html, re.S):
                show("json script", m.group(1).strip(), 2500)
            for m in re.finditer(r"(__NEXT_DATA__|__NUXT__|window\.__[A-Z_]+__)", html):
                show("data blob at", html[m.start():m.start() + 1500], 1500)
                break
            body = re.sub(r"<script.*?</script>|<style.*?</style>", "", html, flags=re.S)
            for word in ("Pick", "Sharp money", "Published", "Final", "¢"):
                i = body.find(word)
                if i >= 0:
                    show(f"around {word!r}", body[max(0, i - 600):i + 900], 1500)
        except Exception as e:
            print("sigorum page:", e)
