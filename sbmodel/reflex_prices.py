"""What Polymarket's prices say of the Reflex picks (sbmodel/reflex.py; Jan 2): whether our own price forecast backs a pick before
it is sent, and each pick's closing price once its game has begun.

The check. A pick is sent only if the forecast (sbmodel/forecast.py) has our side's price rising `reflex_forecast_min` cents
(0.5) or more by the start. The rule that finds the picks, run on Polymarket's trades of Sep 7 to Jan 1, made 1,756 that could
be checked at the time the bot posts. By the closing price the 30% the forecast backed then were worth 1.9% ±0.6 of the stake, and
the other 70% 0.2% ±0.3 (95% ranges, by game), which is less than a sportsbook's odds usually cost.

- Each pick is checked once, by the first run after it is saved, on the market of its game and bet type with the nearest line
  that has a call, at most NEAR points from ours. Backed, it is sent with the forecast on its card. Otherwise it is skipped, as it
  is without a call: under $300 bet there, no clear price, a game that last traded more than `reflex_forecast_quiet` minutes ago.
- A skipped pick is never sent. It is marked as removed too, so whatever leaves the removed picks out leaves it out as well.
- The forecast reaches 48 hours ahead, so a pick on a later game waits for a run that has the game in reach. If the forecast
  fails, or neither ESPN nor the pick's own names lead to the game at Polymarket, it waits for the next run. One whose game begins
  first is skipped.
- A skipped pick that a later scan finds again can be offered anew: put the price of that moment and its time in the row, empty
  its removed_at, and it is checked again. In the same trades that added a third more picks, worth 1.4% ±0.9.
- `reflex_forecast` at 0 (model_params) turns the check off, and every pick is sent.

The closing price. Once a pick's game has begun, the last midpoint before the start is kept (pm_close), with the one at the
time its odds were taken (pm_price), for the picks sent, removed and skipped alike. They show whether the odds taken are any good
long before the wins and losses can.
"""
from __future__ import annotations

import logging
from collections import Counter
from datetime import datetime, timedelta, timezone

from . import forecast, forecast_feed
from .espn import name_score, our_team, teams_of

log = logging.getLogger(__name__)

WITHIN = timedelta(hours=2)        # how far apart Polymarket and we can have the start of one game
REACH = timedelta(hours=forecast.AHEAD_HOURS - 1)      # a game that starts this soon is in the forecast, if Polymarket has it
NEAR = 2                           # points: a line further from ours than this says little of it
WAIT_S = 600                       # the longest a forecast of our own may take; it needs about 10 seconds
FRESH_S = 6 * 3600                 # a price nobody has traded at for longer than this is no price
# model_params rows of the same name override these.
DEFAULTS = {"reflex_forecast": 1, "reflex_forecast_min": 0.5, "reflex_forecast_quiet": 50.0}

# schema.sql has these columns too; a scan can come before the nightly that applies it.
COLUMNS = {"checked_at": "timestamptz", "forecast_cents": "double precision", "skipped_at": "timestamptz", "pm_condition": "text",
           "pm_token": "text", "pm_line": "double precision", "pm_price": "double precision", "pm_close": "double precision",
           "closed_at": "timestamptz"}
# A pick still to be checked before it can be sent: a new one, or a skipped one that was offered again.
UNCHECKED = "(sent_at IS NULL AND removed_at IS NULL AND result IS NULL AND (checked_at IS NULL OR skipped_at IS NOT NULL))"
CHECKED_SQL = f"""
UPDATE reflex_picks SET checked_at = now(), forecast_cents = %(cents)s, pm_condition = %(cond)s, pm_token = %(token)s,
    pm_line = %(line)s, skipped_at = CASE WHEN %(why)s::text IS NOT NULL THEN now() END,
    removed_at = CASE WHEN %(why)s::text IS NOT NULL THEN now() END, removed_note = 'Skipped: ' || %(why)s::text
WHERE id = %(id)s AND {UNCHECKED}
"""
TO_CLOSE_SQL = """
SELECT * FROM reflex_picks WHERE closed_at IS NULL AND game_start BETWEEN now() - interval '14 days' AND now() - interval '5 minutes'
ORDER BY game_start, id
"""
# The markets the wallets we follow have traded, in the shape of forecast_feed.markets.
STORED_SQL = """
SELECT m.condition_id AS cond, m.event_slug AS ev, m.event_title AS title, m.sport, m.market_type AS mt, m.line, m.outcomes->>0 AS o0,
       m.outcomes->>1 AS o1, extract(epoch FROM m.game_start)::bigint AS gs, array_agg(t.token_id ORDER BY t.outcome_index) AS tokens
FROM markets m JOIN tokens t USING (condition_id)
WHERE m.game_start BETWEEN %(start)s - %(within)s AND %(start)s + %(within)s AND m.sport = %(sport)s AND m.market_type = %(kind)s
GROUP BY m.condition_id HAVING count(*) = 2
"""
CLOSED_SQL = """
UPDATE reflex_picks SET pm_condition = %(pm_condition)s, pm_token = %(pm_token)s, pm_line = %(pm_line)s, pm_price = %(pm_price)s,
    pm_close = %(pm_close)s, closed_at = now()
WHERE id = %(id)s
"""


def add_columns(conn) -> None:
    """Only when one is missing: an ALTER TABLE waits for everyone else who uses the table."""
    have = {r["column_name"] for r in conn.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = 'reflex_picks'")}
    if not have >= set(COLUMNS):
        conn.execute("SET LOCAL lock_timeout = '60s'")
        conn.execute("ALTER TABLE reflex_picks " + ", ".join(f"ADD COLUMN IF NOT EXISTS {c} {kind}" for c, kind in COLUMNS.items()))
    conn.commit()


def settings(conn) -> dict:
    prm = dict(DEFAULTS)
    for r in conn.execute("SELECT key, value FROM model_params WHERE key = ANY(%s)", (list(DEFAULTS),)):
        prm[r["key"]] = float(r["value"])
    conn.commit()
    return prm


# ---- a pick's market --------------------------------------------------------------------------------------------------------

def names(espn, r: dict) -> list[list[str]]:
    """What the visitors and the home team are called: by the pick and, if ESPN has the game, by ESPN in every way it does.
    Polymarket has its own names for some: the Mammoth are "Utah" there, and UConn is "Connecticut Huskies"."""
    game = espn.find_game(r["sport"], f"{r['away']} vs. {r['home']}", r["game_start"])
    known = [our_team(game, {"kind": "team", "team": name}) for name in (r["away"], r["home"])]
    return [[name, *(team["names"] if team else [])] for name, team in zip((r["away"], r["home"]), known)]


def _alike(theirs: str, ours: list[str]) -> float:
    """How much of a team's name at Polymarket is among ours (0 to 1). If all we have is the pick's short name, how much of that
    is in theirs."""
    return name_score(theirs, ours) if len(ours) > 1 else name_score(ours[0], [theirs])


def sides(r: dict, ours: list[list[str]], markets: list[dict]) -> list[dict]:
    """Our side of a pick in the markets on its game and bet type, the nearest line first: {"at": the market's place in markets,
    "side": which outcome is ours, "line": its line for our side, "gap": how many points that is from the pick's}. ours: names()."""
    if r["market_type"] != "totals":
        away, home = (name_score(r["side"], n) for n in ours)
        if away == home:
            return []
        ours = ours if away > home else ours[::-1]         # our team first
    start, found = r["game_start"].timestamp(), []
    for at, m in enumerate(markets):
        if m["sport"] != r["sport"] or m["mt"] != r["market_type"] or abs(m["gs"] - start) > WITHIN.total_seconds():
            continue
        teams = teams_of(m["title"])
        alike = max(min(_alike(a, ours[0]), _alike(b, ours[1])) for a, b in (teams, teams[::-1])) if teams else 0
        if alike >= 0.5:
            found.append((alike, -abs(m["gs"] - start), m["ev"], at))
    out, game = [], max(found)[2] if found else None
    for *_, ev, at in found:
        if ev != game:
            continue
        m = markets[at]
        if r["market_type"] == "totals":
            first, second = (o == r["side"] for o in (m["o0"], m["o1"]))
        else:
            first, second = (_alike(o, ours[0]) for o in (m["o0"], m["o1"]))
        if first == second:
            continue
        side, line = int(second > first), None
        if r["line"] is not None:
            if m["line"] is None:
                continue
            line = -m["line"] if side and r["market_type"] == "spreads" else m["line"]        # a spread is the first outcome's
        gap = 0.0 if line is None else abs(line - r["line"])
        if gap <= NEAR:
            out.append({"at": at, "side": side, "line": line, "gap": gap})
    return sorted(out, key=lambda s: s["gap"])


# ---- the check ---------------------------------------------------------------------------------------------------------------

def ask(r: dict, ours: list[list[str]], calls: forecast.Calls, prm: dict) -> dict:
    """What the forecast says of a pick, for CHECKED_SQL: our side at Polymarket on the line nearest ours (the one more money is on,
    of two), the call in cents on the nearest line that has one, and why that doesn't back the pick, None if it does."""
    found = sorted(sides(r, ours, calls.markets), key=lambda s: (s["gap"], -calls.volume[s["at"]]))
    out = {"id": r["id"], "cents": None, "cond": None, "token": None, "line": None}
    if not found:
        line = "" if r["line"] is None else f" within {NEAR} points of this line"
        return {**out, "why": f"no forecast: Polymarket has no traded market on this game{line}"}
    tokens = [calls.markets[s["at"]]["tokens"][s["side"]] for s in found]
    limits = {"rule_forecast_min": prm["reflex_forecast_min"], "rule_forecast_quiet": prm["reflex_forecast_quiet"]}
    said = [(call, *forecast.check(call, limits)) for call in map(calls.side, tokens)]
    call, code, why = next((x for x in said if x[1] != "no_call"), said[0])
    if code == "call":
        why = f"our forecast has the price moving {call['cents']:+.2f}c by the start, a pick needs {prm['reflex_forecast_min']:+g}c"
    return {**out, "cond": calls.markets[found[0]["at"]]["cond"], "token": tokens[0], "line": found[0]["line"], "cents": call["cents"],
            "why": why}


def check(conn, client, espn, scan: forecast.Scan | None = None) -> dict:
    """Ask the forecast about the picks that haven't been checked, and mark each as good to send or as skipped. scan: this run's
    forecast, if it has one; otherwise, or if that failed, one is worked out here. Returns how many were backed and skipped, and
    how many wait."""
    prm = settings(conn)
    if not prm["reflex_forecast"]:
        conn.execute(f"UPDATE reflex_picks SET checked_at = now(), skipped_at = NULL WHERE {UNCHECKED}")
        conn.commit()
        return {}
    rows = [dict(r) for r in conn.execute(f"SELECT * FROM reflex_picks WHERE {UNCHECKED} ORDER BY game_start, id")]
    conn.commit()
    now, out, calls = datetime.now(timezone.utc), Counter(), None
    if any(now < r["game_start"] <= now + REACH for r in rows):
        calls = (scan and scan.get()) or forecast.Scan(client).get(WAIT_S)
    for r in rows:
        if r["game_start"] <= now:
            answer = {"id": r["id"], "cents": None, "cond": None, "token": None, "line": None,
                      "why": "its game began before the forecast could be asked"}
        elif calls is None or r["game_start"] > now + REACH:
            out["waiting"] += 1
            continue
        else:
            ours = names(espn, r)
            answer = ask(r, ours, calls, prm)
            if answer["cond"] is None and min(map(len, ours)) == 1:      # ESPN may name the game to us next time
                out["waiting"] += 1
                continue
        if conn.execute(CHECKED_SQL, answer).rowcount:     # 0: taken back or sent meanwhile
            out["skipped" if answer["why"] else "backed"] += 1
        conn.commit()
    return dict(out)


# ---- the closing price -------------------------------------------------------------------------------------------------------

def closing(conn, client, espn) -> int:
    """Keep the closing price of the picks whose games have begun. Returns how many were read. A market that Polymarket has moved to
    a later start waits for that one; a pick with no market or no price there is given up after two days."""
    rows = [dict(r) for r in conn.execute(TO_CLOSE_SQL)]
    for r in rows:
        if r["pm_token"] is None or r["pm_line"] != r["line"]:      # not checked, or on another line than ours: see what we have
            stored = [dict(m) for m in conn.execute(STORED_SQL, {"start": r["game_start"], "within": WITHIN, "sport": r["sport"],
                                                                 "kind": r["market_type"]})]
            best = next(iter(sides(r, names(espn, r), stored) if stored else []), None)
            if best and (r["pm_token"] is None or best["gap"] < abs(r["pm_line"] - r["line"])):
                m = stored[best["at"]]
                r.update(pm_condition=m["cond"], pm_token=m["tokens"][best["side"]], pm_line=best["line"])
    conn.commit()
    now, found = datetime.now(timezone.utc), [r for r in rows if r["pm_token"]]
    listed = forecast.on_gamma(client, [{"condition_id": r["pm_condition"]} for r in found]) if found else {}
    begun = {c: m for c, m in listed.items() if m["game_start"] and m["game_start"] < now - timedelta(minutes=5)}
    markets = [{"cond": c, "tokens": m["token_ids"], "gs": int(m["game_start"].timestamp()), "sport": m["sport"]} for c, m in begun.items()]
    tape = forecast.Tape(markets, forecast_feed.trades(client, markets)) if markets else None
    read = 0
    for r in rows:
        where = tape.place.get(r["pm_token"]) if tape else None
        if where:
            r.update(pm_price=tape.mid(*where, int(r["placed_at"].timestamp()), FRESH_S), pm_close=tape.close(*where, FRESH_S))
            read += r["pm_close"] is not None
        if r["pm_close"] is None and (r["pm_token"] and not where or r["game_start"] > now - timedelta(days=2)):
            continue
        conn.execute(CLOSED_SQL, r)
    conn.commit()
    return read
