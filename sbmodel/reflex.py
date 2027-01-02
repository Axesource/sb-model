"""Reflex picks on Discord beside the rules' bets (Dec 29: "transfer these picks to the sb model like how you did
for the polymarket discord notifications").

They are paper bets at sportsbooks, found on Reflex Odds in a Claude session: a side that nearly all the big exchange
bets are on and that the line has moved toward. The grade says how much of the money resting near the line agrees, and
sets the stake: A 2 units, B 1, C half. The session writes each pick to reflex_picks (schema.sql) with the price and
book of that moment, and neither changes afterwards. They have a $10,000 bankroll and a record of their own: nothing
here reads or writes the rules' bets, and discord_record.py doesn't count these.

Every bet scan and wallet run (and `python -m sbmodel reflex`, at once) sends the picks not sent yet to the new bets'
channel (DISCORD_WEBHOOK_URL), grades finished games by ESPN's final scores, and posts what has settled, with the record
after it, to the record's channel (DISCORD_RECORD_WEBHOOK_URL). From DAILY_HOUR on, Toronto time, the record also goes out
once a day, whether or not anything settled. A row is marked in the same transaction as its message, so a send that fails is
tried again by the next run, and two runs at once don't send a pick twice.

Since Jan 2 a pick is only sent if our own price forecast backs it; the others are skipped (reflex_prices.py, which also keeps
every pick's closing price).

A pick that stops passing the scan before its game is taken back (Dec 30: "if it doesnt pass the scan anymore ... send out
another alert saying removed"). The session sets removed_at and removed_note, the next run says so once in the new bets'
channel, and from then on the pick isn't counted. If the game starts before that message could go, the pick stands. Whoever bet a
removed pick when it was posted still holds it, so the removed picks are graded too, and so are the skipped ones: the record has a
line of their own for each, outside its totals.
"""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timedelta

from . import discord, discord_record, reflex_prices
from .client import PolymarketClient
from .discord import GREEN, RED, _plain, post
from .discord_record import DAILY_HOUR, GREY, _cash, _signed, score
from .espn import Espn, our_team
from .notify import _money, _num
from .schedule import TORONTO, next_scan

log = logging.getLogger(__name__)

UNIT, BANKROLL = 100, 10_000
BLUE, GOLD = 0x3498DB, 0xF1C40F
GRADES = {"A": GOLD, "B": BLUE, "C": GREY}
SPORTS = {"nhl": "🏒", "nba": "🏀", "cbb": "🏀", "nfl": "🏈", "cfb": "🏈", "mlb": "⚾"}
RESULTS = {"won": "✅", "lost": "❌", "push": "➖"}
DASHBOARD_URL = "https://claude.ai/artifact/ErzQ66ZBjY84nYtfjkKu37"      # private: it opens for its owner only
PER_MESSAGE = 8      # Discord takes 10 embeds a message, but only 6,000 characters over all of them
MAX_LISTED = 10      # settled picks named in one post

# Taken back, and either the channel was told or it never heard of the pick.
TAKEN_BACK = "(removed_at IS NOT NULL AND (removed_sent_at IS NOT NULL OR sent_at IS NULL))"

# The checked picks not sent yet, marked as sent until the message fails (then rolled back). One whose game has just started
# still goes out, so a failed send isn't lost.
NEW_SQL = f"""
UPDATE reflex_picks SET sent_at = now() WHERE id IN (
    SELECT id FROM reflex_picks
    WHERE sent_at IS NULL AND removed_at IS NULL AND result IS NULL AND NOT {reflex_prices.UNCHECKED}
      AND game_start > now() - interval '3 hours'
    ORDER BY game_start, id LIMIT %s FOR UPDATE)
RETURNING *
"""
# The picks taken back that the channel still has as good, up to the start of their game: after it there's nothing to warn of.
REMOVED_SQL = """
UPDATE reflex_picks SET removed_sent_at = now() WHERE id IN (
    SELECT id FROM reflex_picks
    WHERE removed_at IS NOT NULL AND removed_sent_at IS NULL AND sent_at IS NOT NULL AND result IS NULL AND game_start > now()
    ORDER BY game_start, id LIMIT %s FOR UPDATE)
RETURNING *
"""
OPEN_SQL = f"""
SELECT * FROM reflex_picks WHERE result IS NULL AND game_start < now() - interval '2 hours'
  AND (NOT {TAKEN_BACK} OR game_start > now() - interval '14 days')
ORDER BY game_start, id
"""
ALL_SQL = f"SELECT *, {TAKEN_BACK} AS taken_back, {reflex_prices.UNCHECKED} AS unchecked FROM reflex_picks ORDER BY game_start, id"
GRADE_SQL = """
UPDATE reflex_picks SET result = %s, score = %s, profit = %s, flat_profit = %s, graded_at = now()
WHERE id = %s AND result IS NULL
"""
# The day's record is claimed before it's posted, under a key of its own beside the rules' "daily:" ones.
DAILY_SQL = "INSERT INTO discord_record (key) VALUES (%s) ON CONFLICT DO NOTHING RETURNING key"
# What has been sent was good to send, so it isn't checked again.
AGAIN_SQL = """
UPDATE reflex_picks SET checked_at = coalesce(checked_at, sent_at), sent_at = NULL
WHERE result IS NULL AND removed_at IS NULL AND sent_at IS NOT NULL
"""
SETTLED_SQL = f"""
UPDATE reflex_picks SET result_sent_at = now() WHERE result IS NOT NULL AND result_sent_at IS NULL AND NOT {TAKEN_BACK} RETURNING id
"""

def _odds(v: int) -> str:
    return f"{'+' if v > 0 else '−'}{abs(v)}"

def _units(stake: float) -> str:
    n = _num(stake / UNIT, 2)
    return f"{n} unit{'' if n == '1' else 's'}"

def winnings(stake: float, odds: int) -> float:
    return round(stake * (odds / 100 if odds > 0 else 100 / -odds), 2)

def needs(odds: int) -> float:
    """The chance at which a bet at these odds breaks even."""
    return 100 / (odds + 100) if odds > 0 else -odds / (100 - odds)

def pick_name(r: dict) -> str:
    if r["market_type"] == "totals":
        return f"{r['side']} {r['line']:g}"
    if r["market_type"] == "spreads":
        return f"{r['side']} {'+' if r['line'] > 0 else '−' if r['line'] < 0 else ''}{abs(r['line']):g}"
    return f"{r['side']} to win"

def _bar(pct: float) -> str:
    full = max(0, min(10, round(pct / 10)))
    return "█" * full + "░" * (10 - full)

def _meters(r: dict) -> str:
    """Our side's share of the big bets, of the resting money and of the books that moved, as bars in a code block, and how far
    our forecast has its price moving."""
    rows = []
    big = re.match(r"\s*(\d+)%(?:\s*\((\d+)-(\d+)\))?", r["big_bets"] or "")
    rest = re.match(r"\s*(\d+)%", r["resting"] or "")
    if big:
        rows.append(("Big bets", int(big[1]), f"{big[1]}%" + (f" {big[2]}–{big[3]}" if big[2] else "")))
    if rest:
        rows.append(("Resting", int(rest[1]), f"{rest[1]}%"))
    if r.get("books_total"):
        moved = "" if r["line_pts"] is None else f" {_signed(r['line_pts'], 1, '')}"
        rows.append(("Books", 100 * r["books_toward"] / r["books_total"], f"{r['books_toward']}/{r['books_total']}{moved}"))
    lines = [f"{name:<8} {_bar(p)} {text}" for name, p, text in rows]
    if r.get("forecast_cents") is not None:
        lines.append(f"Forecast {_signed(r['forecast_cents'], 1, 'c')} by the start")
    return "```\n" + "\n".join(lines) + "\n```" if lines else ""

def embed(r: dict) -> dict:
    """One pick as a card: its color is its grade. <t:...> shows a time in the reader's own time zone."""
    start, odds = int(r["game_start"].timestamp()), r["odds"]
    chance = "" if r["win_chance"] is None else f"Odds give it {100 * r['win_chance']:.1f}%, it needs {100 * needs(odds):.1f}%. "
    note = f"*{_plain(r['line_note'])[:120]}*" if r.get("line_note") else ""
    return {"title": f"{SPORTS.get(r['sport'], '🎯')} {pick_name(r)}  {_odds(odds)}"[:120], "color": GRADES[r["grade"]],
            "description": f"{_plain(r['away'])[:60]} at {_plain(r['home'])[:60]} · <t:{start}:f> (<t:{start}:R>)\n"
                           f"**Grade {r['grade']}** · **{_money(r['stake'])}** to win **${winnings(r['stake'], odds):,.2f}** · "
                           f"{_plain(r['book'])[:60]}\n{_meters(r)}{note}",
            "footer": {"text": chance + "Paper bet, price locked"}, "timestamp": r["placed_at"].isoformat()}

def headline(rows: list[dict]) -> str:
    """The text above the cards, which is what a phone notification shows."""
    if len(rows) > 1:
        return f"{len(rows)} new Reflex picks, {_money(sum(r['stake'] for r in rows))} at risk"
    r = rows[0]
    return f"Reflex pick: {_plain(pick_name(r))} at {_odds(r['odds'])}, {_money(r['stake'])}, grade {r['grade']}"

def _why(r: dict) -> str:
    return _plain(r["removed_note"] or "It no longer passes the scan")[:200]

def removed_embed(r: dict) -> dict:
    """A pick taken back, as a red card: what it was and why it no longer holds."""
    start = int(r["game_start"].timestamp())
    return {"title": f"🚫 Removed: {pick_name(r)}  {_odds(r['odds'])}"[:120], "color": RED,
            "description": f"{_plain(r['away'])[:60]} at {_plain(r['home'])[:60]} · <t:{start}:f> (<t:{start}:R>)\n"
                           f"**Why:** {_why(r)}",
            "footer": {"text": "Paper bet, no longer counted in the record"}, "timestamp": r["removed_at"].isoformat()}

def removed_headline(rows: list[dict]) -> str:
    if len(rows) > 1:
        return f"🚫 {len(rows)} Reflex picks removed"
    return f"🚫 Reflex pick removed: {_plain(pick_name(rows[0]))}. {_why(rows[0])}"

def _send(conn, sql: str, text, card, url: str | None, http, sleep) -> int:
    """Post the rows an UPDATE marks as sent, a message at a time, until none are left. Returns how many went."""
    url, sent = discord._url(url), 0
    while url:
        rows = sorted((dict(r) for r in conn.execute(sql, (PER_MESSAGE,)).fetchall()), key=lambda r: (r["game_start"], r["id"]))
        if rows:
            post(url, {"content": f"{text(rows)}\n[Open the dashboard](<{DASHBOARD_URL}>)", "embeds": [card(r) for r in rows]},
                 http, sleep)
        conn.commit()
        if not rows:
            break
        sent += len(rows)
    return sent

def send_new(conn, url: str | None = None, http=None, sleep=time.sleep) -> int:
    """Send each new pick once. Returns how many went."""
    return _send(conn, NEW_SQL, headline, embed, url, http, sleep)

def send_removed(conn, url: str | None = None, http=None, sleep=time.sleep) -> int:
    """Say once of each pick taken back that it no longer stands, before its game starts. Returns how many went."""
    return _send(conn, REMOVED_SQL, removed_headline, removed_embed, url, http, sleep)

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

def _line(name: str, rows: list[dict]) -> str:
    return f"{name:<10}{_tally(rows) + ' ':<8}{_signed(sum(r['profit'] for r in rows) / UNIT, 2, 'u')}"

def against_close(rows: list[dict]) -> list[float]:
    """How much better than Polymarket's closing price each pick's odds were, in percent of the stake: what a bet at them is worth
    at that price, less the stake. Only the picks whose price there is for the very same line."""
    return [100 * (r["pm_close"] / needs(r["odds"]) - 1) for r in rows if r["pm_close"] is not None and r["pm_line"] == r["line"]]

def _extras(counted: list[dict], removed: list[dict], skipped: list[dict]) -> list[str]:
    """The record's last lines: how the picks outside it did, and how the odds taken compare with the closing price."""
    apart = [_line(name, done) for name, rows in (("Removed", removed), ("Skipped", skipped)) if (done := [r for r in rows if r["result"]])]
    closes = [f"{name:<10}{_signed(sum(v) / len(v), 1, '%'):<8}beat {sum(x > 0 for x in v)}/{len(v)}"
              for name, rows in (("Counted", counted), ("Removed", removed), ("Skipped", skipped)) if (v := against_close(rows))]
    return (["", "Not counted"] + apart if apart else []) + (["", "Odds vs Polymarket's close"] + closes if closes else [])

def message(every: list[dict], fresh: set[str], daily: bool = False, check: datetime | None = None) -> dict:
    """The picks that just settled, if any, and the record. Its first line is what a phone shows; check is when finished
    games are looked at next."""
    rows = [r for r in every if not r["taken_back"]]
    skipped = [r for r in every if r["taken_back"] and r["skipped_at"]]
    removed = [r for r in every if r["taken_back"] and r["sent_at"]]       # a pick taken back before it was sent is never mentioned
    done = [r for r in rows if r["result"]]
    new = [r for r in done if r["id"] in fresh]
    pnl, staked, made = sum(r["profit"] for r in done), sum(r["stake"] for r in done), sum(r["profit"] for r in new)
    won, lost = (sum(r["result"] == k for r in done) for k in ("won", "lost"))
    waiting = [r for r in rows if not r["result"] and not r["unchecked"]]
    color = lambda v: GREEN if v > 0 else RED if v < 0 else GREY  # noqa: E731
    units = _signed(pnl / UNIT, 2, "u")
    table = [("Profit", f"{_cash(pnl)} ({units})"), ("Bankroll", f"${BANKROLL + pnl:,.2f}"),
             ("ROI", _signed(100 * pnl / staked, 1, "%") if staked else "none yet"),
             ("Win rate", f"{100 * won / (won + lost):.0f}%" if won + lost else "none yet"),
             (f"Flat ${UNIT}", _cash(sum(r["flat_profit"] for r in done)))]
    by_grade = [(g, [r for r in done if r["grade"] == g]) for g in "ABC"]
    grades = [_line(f"Grade {g}", some) for g, some in by_grade if some]
    left = f"{len(waiting)} open, {_money(sum(r['stake'] for r in waiting))} at risk" if waiting else "No open picks"
    if unchecked := sum(r["unchecked"] for r in rows):
        left += f", {unchecked} waiting for the forecast"
    text, embeds = f"Reflex daily record: {_tally(done)}, {units} · {left}", []
    if new:
        lines = [f"{RESULTS[r['result']]} **{_plain(pick_name(r))[:80]}** {_odds(r['odds'])} · **{_cash(r['profit'])}**\n"
                 f"Grade {r['grade']} · {_plain(r['score'])[:90]}" for r in new[:MAX_LISTED]]
        if len(new) > MAX_LISTED:
            lines.append(f"and {len(new) - MAX_LISTED} more")
        first = f"{RESULTS[new[0]['result']]} {_plain(pick_name(new[0]))} {_cash(made)}" if len(new) == 1 else f"{len(new)} settled, {_cash(made)}"
        text = f"Reflex: {first} · record {_tally(done)}, {units}"
        embeds.append({"title": f"{_cash(made)} from {len(new)} pick{'s' if len(new) > 1 else ''}", "color": color(made),
                       "description": "\n".join(lines)})
    when = f"Next check for results: <t:{int(check.timestamp())}:t>. A result posts only once a pick has settled." if check else ""
    embeds.append({"title": f"{'Daily ' if daily else ''}Reflex record {_tally(done)}", "url": DASHBOARD_URL, "color": color(pnl),
                   "description": "```\n" + "\n".join([f"{n:<10}{v}" for n, v in table] + ([""] + grades if grades else []) +
                                                     _extras(rows, removed, skipped)) + f"\n```{when}",
                   "footer": {"text": f"{left}. Paper bets, kept apart from the Polymarket record."}})
    return {"content": text, "embeds": embeds}

def send_results(conn, url: str | None = None, http=None, sleep=time.sleep, now: datetime | None = None) -> int:
    """Post each settled pick once, with the record, and once a day from DAILY_HOUR on, Toronto time, the record whether or
    not anything settled. Returns how many settled picks went."""
    url = discord_record._url(url)
    if not url:
        return 0
    local = (now or datetime.now(TORONTO)).astimezone(TORONTO)
    fresh = {r["id"] for r in conn.execute(SETTLED_SQL).fetchall()}
    rows = [dict(r) for r in conn.execute(ALL_SQL).fetchall()]
    daily = bool(rows) and local.hour >= DAILY_HOUR and \
        conn.execute(DAILY_SQL, (f"reflex-daily:{local:%Y-%m-%d}",)).fetchone() is not None
    if fresh or daily:
        post(url, message(rows, fresh, daily, next_scan(local)), http, sleep, discord_record.SECRET)
    conn.commit()
    return len(fresh)

def run(conn, espn=None, http=None, again: bool = False, client=None, scan=None) -> dict:
    """Check the new picks, send, grade, read the closing prices and post; with again, the open picks once more. client:
    Polymarket's; scan: this run's price forecast (forecast.Scan), if it has one. Never raises: the run that calls it has the
    rules' bets to see to."""
    espn, client = espn or Espn(), client or PolymarketClient()

    def attempt(name: str, step):
        try:
            return step()
        except Exception as e:      # post() keeps the webhook's address out of its errors
            conn.rollback()
            log.warning("Reflex picks not %s this run: %s", name, str(e)[:200])
            return "failed"

    def ready():
        reflex_prices.add_columns(conn)
        if again:
            conn.execute(AGAIN_SQL)
            conn.commit()

    attempt("made ready", ready)
    return {name: attempt(name, step) for name, step in (
        ("checked", lambda: reflex_prices.check(conn, client, espn, scan)), ("sent", lambda: send_new(conn, http=http)),
        ("removed", lambda: send_removed(conn, http=http)), ("graded", lambda: grade(conn, espn)),
        ("closed", lambda: reflex_prices.closing(conn, client, espn)), ("settled posted", lambda: send_results(conn, http=http)))}
