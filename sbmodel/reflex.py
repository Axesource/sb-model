"""Reflex picks on Discord beside the rules' bets (Dec 29: "transfer these picks to the sb model like how you did
for the polymarket discord notifications").

They are paper bets at sportsbooks, found on Reflex Odds in a Claude session: a side that nearly all the big exchange
bets are on and that the line has moved toward. The grade says how much of the money resting near the line agrees, and
sets the stake: A 2 units, B 1, C half. The session writes each pick to reflex_picks (schema.sql) with the price and
book of that moment, and neither changes afterwards. They have a $10,000 bankroll and a record of their own: nothing
here reads or writes the rules' bets, and discord_record.py doesn't count these.

Every bet scan and wallet run (and `python -m sbmodel reflex`, at once) sends the picks not sent yet to the new bets'
channel (DISCORD_WEBHOOK_URL), grades finished games by ESPN's final scores, and posts what has settled, with the record
after it, to the record's channel (DISCORD_RECORD_WEBHOOK_URL). A row is marked in the same transaction as its message,
so a send that fails is tried again by the next run, and two runs at once don't send a pick twice.
"""
from __future__ import annotations

import logging
import time
from datetime import timedelta

from . import discord, discord_record
from .discord import GREEN, RED, _plain, post
from .discord_record import GREY, _cash, _signed, score
from .espn import Espn, our_team
from .notify import _money, _num

log = logging.getLogger(__name__)

UNIT, BANKROLL = 100, 10_000
BLUE = 0x3498DB
PER_MESSAGE = 8      # Discord takes 10 embeds a message, but only 6,000 characters over all of them
MAX_LISTED = 10      # settled picks named in one post

# The picks not sent yet, marked as sent until the message fails (then rolled back). One whose game has just started still
# goes out, so a failed send isn't lost.
NEW_SQL = """
UPDATE reflex_picks SET sent_at = now() WHERE id IN (
    SELECT id FROM reflex_picks
    WHERE sent_at IS NULL AND result IS NULL AND game_start > now() - interval '3 hours'
    ORDER BY game_start, id LIMIT %s FOR UPDATE)
RETURNING *
"""
OPEN_SQL = """
SELECT * FROM reflex_picks WHERE result IS NULL AND game_start < now() - interval '2 hours' ORDER BY game_start, id
"""
GRADE_SQL = """
UPDATE reflex_picks SET result = %s, score = %s, profit = %s, flat_profit = %s, graded_at = now()
WHERE id = %s AND result IS NULL
"""
SETTLED_SQL = """
UPDATE reflex_picks SET result_sent_at = now() WHERE result IS NOT NULL AND result_sent_at IS NULL RETURNING id
"""

def _odds(v: int) -> str:
    return f"{'+' if v > 0 else '−'}{abs(v)}"

def _units(stake: float) -> str:
    n = _num(stake / UNIT, 2)
    return f"{n} unit{'' if n == '1' else 's'}"

def winnings(stake: float, odds: int) -> float:
    return round(stake * (odds / 100 if odds > 0 else 100 / -odds), 2)

def pick_name(r: dict) -> str:
    if r["market_type"] == "totals":
        return f"{r['side']} {r['line']:g}"
    if r["market_type"] == "spreads":
        return f"{r['side']} {'+' if r['line'] > 0 else '−' if r['line'] < 0 else ''}{abs(r['line']):g}"
    return f"{r['side']} to win"

def embed(r: dict) -> dict:
    """One pick as a Discord embed. <t:...> shows a time in the reader's own time zone."""
    start, placed = int(r["game_start"].timestamp()), int(r["placed_at"].timestamp())
    fields = [("Odds", f"{_odds(r['odds'])} at {_plain(r['book'])[:60]}"),
              ("Stake", f"{_money(r['stake'])} ({_units(r['stake'])})"),
              ("To win", f"${winnings(r['stake'], r['odds']):,.2f}"),
              ("Grade", r["grade"]),
              ("Win chance by the odds", "?" if r["win_chance"] is None else f"{100 * r['win_chance']:.1f}%"),
              ("Big bets on this side", _plain(r["big_bets"])[:60] or "?"),
              ("Resting money", _plain(r["resting"])[:60] or "?")]
    return {"title": f"Reflex pick: {pick_name(r)}"[:120], "color": BLUE,
            "description": f"{r['sport'].upper()} · {_plain(r['away'])[:60]} at {_plain(r['home'])[:60]}\n"
                           f"Starts <t:{start}:f> (<t:{start}:R>)\nPrice taken <t:{placed}:f>",
            "fields": [{"name": n, "value": v, "inline": True} for n, v in fields],
            "footer": {"text": "Paper bet at a sportsbook. The price and grade don't change once it's logged."}}

def headline(rows: list[dict]) -> str:
    """The text above the embeds, which is what a phone notification shows."""
    if len(rows) > 1:
        return f"{len(rows)} new Reflex picks"
    r = rows[0]
    return f"Reflex pick: {_plain(pick_name(r))} at {_odds(r['odds'])}, {_money(r['stake'])}, grade {r['grade']}"

def send_new(conn, url: str | None = None, http=None, sleep=time.sleep) -> int:
    """Send each new pick once. Returns how many went."""
    url, sent = discord._url(url), 0
    while url:
        rows = sorted((dict(r) for r in conn.execute(NEW_SQL, (PER_MESSAGE,)).fetchall()),
                      key=lambda r: (r["game_start"], r["id"]))
        if rows:
            post(url, {"content": headline(rows), "embeds": [embed(r) for r in rows]}, http, sleep)
        conn.commit()
        if not rows:
            break
        sent += len(rows)
    return sent

def final(espn, r: dict) -> list[tuple[dict, float]] | None:
    """Both teams with their points once ESPN has the game as final, else None."""
    game = espn.find_game(r["sport"], f"{r['away']} vs. {r['home']}", r["game_start"])
    if not game:
        return None
    start = r["game_start"]
    for day in sorted({(start - timedelta(hours=5)).strftime("%Y%m%d"), start.strftime("%Y%m%d")}):
        for ev in espn.scoreboard(r["sport"], day):
            if str(ev.get("id")) != game["event_id"]:
                continue
            comp = (ev.get("competitions") or [{}])[0]
            kind = (comp.get("status") or ev.get("status") or {}).get("type") or {}
            # A game that is off can come as "completed" too; only a played one is STATUS_FINAL.
            if not kind.get("completed") or not str(kind.get("name")).startswith("STATUS_FINAL"):
                return None
            points = {str((c.get("team") or {}).get("id")): float(c["score"]) for c in comp["competitors"]}
            return [(t, points[t["id"]]) for t in game["teams"]]
    return None

def settle(r: dict, teams: list[tuple[dict, float]]) -> str | None:
    """won, lost or push by the final score, or None if our team can't be told from the other."""
    (a, pa), (b, pb) = teams
    if r["market_type"] == "totals":
        margin = (pa + pb - r["line"]) * (1 if r["side"] == "Over" else -1)
    else:
        ours = our_team({"teams": [a, b]}, {"kind": "team", "team": r["side"]})
        if ours is None:
            return None
        margin = (pa - pb if ours["id"] == a["id"] else pb - pa) + (r["line"] or 0)
    return "won" if margin > 0 else "lost" if margin < 0 else "push"

def grade(conn, espn=None) -> int:
    """Grade the picks whose games have finished. Returns how many."""
    rows, done = [dict(r) for r in conn.execute(OPEN_SQL).fetchall()], 0
    conn.commit()
    espn = espn or (Espn() if rows else None)
    for r in rows:
        teams = final(espn, r)
        result = settle(r, teams) if teams else None
        if result is None:
            continue
        profit, flat = ({"won": winnings(s, r["odds"]), "lost": -s, "push": 0.0}[result] for s in (r["stake"], UNIT))
        line = ", ".join(f"{t['name']} {points:g}" for t, points in teams)
        conn.execute(GRADE_SQL, (result, line, profit, flat, r["id"]))
        conn.commit()
        done += 1
    return done

def _tally(rows: list[dict]) -> str:
    n = {k: sum(r["result"] == k for r in rows) for k in ("won", "lost", "push")}
    return score({"won": n["won"], "lost": n["lost"], "void": n["push"]})

def message(rows: list[dict], fresh: set[str]) -> dict:
    """The picks that just settled and the record after them. Its first line is what a phone shows."""
    done = [r for r in rows if r["result"]]
    new = [r for r in done if r["id"] in fresh]
    pnl, staked = sum(r["profit"] for r in done), sum(r["stake"] for r in done)
    won, lost = (sum(r["result"] == k for r in done) for k in ("won", "lost"))
    waiting = [r for r in rows if not r["result"]]
    lines = [f"**{r['result'].capitalize()} {_cash(r['profit'])}**: {_plain(pick_name(r))[:80]} at {_odds(r['odds'])}, "
             f"{_money(r['stake'])}, grade {r['grade']} ({r['sport'].upper()}, {_plain(r['score'])[:90]})"
             for r in new[:MAX_LISTED]]
    if len(new) > MAX_LISTED:
        lines.append(f"and {len(new) - MAX_LISTED} more")
    made = sum(r["profit"] for r in new)
    color = lambda v: GREEN if v > 0 else RED if v < 0 else GREY  # noqa: E731
    fields = [("Net units", _signed(pnl / UNIT, 2, "u")), ("Cash", _cash(pnl)),
              ("ROI", _signed(100 * pnl / staked, 1, "%")),
              ("Record", _tally(done) + (" (last is pushes)" if len(done) > won + lost else "")),
              ("Win rate", f"{100 * won / (won + lost):.1f}%" if won + lost else "none yet"),
              ("Bankroll", f"${BANKROLL + pnl:,.2f}"),
              (f"Same picks at a flat ${UNIT}", _cash(sum(r["flat_profit"] for r in done))),
              ("Open picks", f"{len(waiting)}, {_money(sum(r['stake'] for r in waiting))}" if waiting else "0")]
    fields = [{"name": n, "value": v, "inline": True} for n, v in fields]
    by_grade = [(g, [r for r in done if r["grade"] == g]) for g in "ABC"]
    fields.append({"name": "By grade", "inline": False, "value": "\n".join(
        f"{g}: {_tally(some)}, {_signed(sum(r['profit'] for r in some) / UNIT, 2, 'u')}" for g, some in by_grade if some)})
    return {"content": f"Reflex record: {_tally(done)}, {_signed(pnl / UNIT, 2, 'u')} ({_cash(pnl)})",
            "embeds": [{"title": f"{len(new)} Reflex pick{'s' if len(new) > 1 else ''} settled: {_cash(made)}",
                        "color": color(made), "description": "\n".join(lines)},
                       {"title": "Reflex record", "color": color(pnl), "fields": fields,
                        "footer": {"text": "Paper bets, kept apart from the Polymarket record. 1 unit is $100."}}]}

def send_results(conn, url: str | None = None, http=None, sleep=time.sleep) -> int:
    """Post each settled pick once, with the record. Returns how many."""
    url = discord_record._url(url)
    if not url:
        return 0
    fresh = {r["id"] for r in conn.execute(SETTLED_SQL).fetchall()}
    if fresh:
        rows = [dict(r) for r in conn.execute("SELECT * FROM reflex_picks ORDER BY game_start, id").fetchall()]
        post(url, message(rows, fresh), http, sleep, discord_record.SECRET)
    conn.commit()
    return len(fresh)

def run(conn, espn=None, http=None) -> dict:
    """Send, grade and post. Never raises: the run that calls it has the rules' bets to see to."""
    out = {}
    for name, step in (("sent", lambda: send_new(conn, http=http)), ("graded", lambda: grade(conn, espn)),
                       ("settled posted", lambda: send_results(conn, http=http))):
        try:
            out[name] = step()
        except Exception as e:      # post() keeps the webhook's address out of its errors
            conn.rollback()
            out[name] = "failed"
            log.warning("Reflex picks not %s this run: %s", name, str(e)[:200])
    return out
