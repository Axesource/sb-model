"""The paper track record in a Discord channel of its own (Hasan, Dec 25: "create another webhook for track record of the
paper bet stats, net units roi cash up/down settled bets and win rate").

Every run that grades (nightly, pregame, grade) posts the bets that have settled since the last post with the record
after them, and once a day, from 9 AM Toronto, the record on its own. It goes through its own webhook, the repository
secret DISCORD_RECORD_WEBHOOK_URL; without it nothing is sent.

The record counts as the dashboard and the bets sheet do: the BETs of rule_picks decided from paper_start (model_params)
on. A bet is settled once it filled and is graded; one that never filled is no bet. Units are $100; ROI is profit over
the money staked on settled bets; the win rate leaves refunds (payout 0.5) out.
"""
from __future__ import annotations

import logging
import os
import time
from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

from .discord import GREEN, RED, _cents, _plain, bet_name, post
from .notify import SHEET_URL

log = logging.getLogger(__name__)

SECRET = "DISCORD_RECORD_WEBHOOK_URL"
UNIT = 100
GREY = 0x95A5A6
TORONTO = ZoneInfo("America/Toronto")
DAILY_HOUR = 9
MAX_LISTED = 10      # settled bets named in one post
MAX_SPORTS = 8

# What has been posted: a settled bet's token, or "daily:<date>". schema.sql has it too (see discord.TABLE_SQL).
TABLE_SQL = """
CREATE TABLE IF NOT EXISTS discord_record (key text PRIMARY KEY, sent_at timestamptz NOT NULL DEFAULT now());
ALTER TABLE discord_record ENABLE ROW LEVEL SECURITY;
"""

BETS_SQL = """
SELECT r.*, d.key IS NOT NULL AS posted FROM rule_picks r LEFT JOIN discord_record d ON d.key = r.token_id
WHERE r.verdict = 'BET' AND r.decided_at >= to_timestamp(coalesce(
      (SELECT value FROM model_params WHERE key = 'paper_start'), 0))
ORDER BY r.game_start, r.graded_at, r.token_id
"""


def _cash(v: float) -> str:
    return f"{'+' if v > 0 else '−' if v < 0 else ''}${abs(v):,.2f}"


def _signed(v: float, digits: int, unit: str) -> str:
    v = round(v, digits)
    return f"{'+' if v > 0 else '−' if v < 0 else ''}{abs(v):.{digits}f}{unit}"


def is_settled(r: dict) -> bool:
    return bool(r["graded_at"] is not None and r["filled"])


def stats(rows: list[dict], bankroll: float) -> dict:
    """The record of these bets, oldest game first."""
    done = [r for r in rows if is_settled(r)]
    decided = [r for r in done if r["payout"] in (0, 1)]
    waiting = [r for r in rows if r["graded_at"] is None and r["filled"] is not False]
    pnl = sum(r["pnl"] or 0 for r in done)
    staked = sum(r["stake"] for r in done)
    won = sum(r["payout"] == 1 for r in decided)
    clvs = [r["clv"] for r in decided if r["clv"] is not None]
    run = peak = drop = 0.0
    for r in done:
        run += r["pnl"] or 0
        peak = max(peak, run)
        drop = max(drop, peak - run)
    streak = 0
    for r in reversed(decided):
        if r["payout"] != decided[-1]["payout"]:
            break
        streak += 1
    sports = defaultdict(lambda: [0, 0, 0.0, 0])
    for r in done:
        s = sports[(r["sport"] or "?").upper()]
        s[0] += r["payout"] == 1
        s[1] += r["payout"] == 0
        s[2] += r["pnl"] or 0
        s[3] += 1
    return {"settled": len(done), "won": won, "lost": len(decided) - won, "void": len(done) - len(decided),
            "win_pct": 100 * won / len(decided) if decided else None, "pnl": pnl, "staked": staked,
            "roi_pct": 100 * pnl / staked if staked else None, "bankroll": bankroll + pnl,
            "clv_pct": 100 * sum(clvs) / len(clvs) if clvs else None,
            "beat_pct": 100 * sum(c > 0 for c in clvs) / len(clvs) if clvs else None,
            "avg_stake": staked / len(done) if done else None, "drawdown": drop,
            "streak": f"{'W' if decided[-1]['payout'] == 1 else 'L'}{streak}" if decided else None,
            "open": len(waiting), "open_stake": sum(r["stake"] for r in waiting),
            "filled_stake": sum(r["stake"] for r in waiting if r["filled"]),
            "unfilled": sum(r["filled"] is False for r in rows),
            "sports": sorted(sports.items(), key=lambda kv: (-kv[1][3], kv[0]))}


def score(s: dict) -> str:
    return f"{s['won']}–{s['lost']}" + (f"–{s['void']}" if s["void"] else "")


def record_embed(s: dict, start: float, title: str) -> dict:
    """The record as a Discord embed."""
    none = "none yet"
    fields = [("Net units", _signed(s["pnl"] / UNIT, 2, "u")),
              ("Cash", _cash(s["pnl"])),
              ("ROI", none if s["roi_pct"] is None else _signed(s["roi_pct"], 1, "%")),
              ("Record", score(s) + (" (last is refunds)" if s["void"] else "")),
              ("Win rate", none if s["win_pct"] is None else f"{s['win_pct']:.1f}%"),
              ("Settled bets", str(s["settled"])),
              ("Bankroll", f"${s['bankroll']:,.2f}"),
              ("Average stake", none if s["avg_stake"] is None else f"${s['avg_stake']:,.0f}"),
              ("Streak", s["streak"] or none),
              ("Closing line value", none if s["clv_pct"] is None else
               f"{_signed(s['clv_pct'], 2, '%')}, beat the close {s['beat_pct']:.0f}%"),
              ("Biggest drawdown", _cash(-s["drawdown"])),
              ("Open bets", f"{s['open']}, ${s['open_stake']:,.0f} (${s['filled_stake']:,.0f} filled)"
               if s["open"] else "0")]
    fields = [{"name": n, "value": v, "inline": True} for n, v in fields]
    if s["sports"]:
        lines = [f"{_plain(k)[:20]}: {w}–{l}, {_signed(p / UNIT, 2, 'u')}" for k, (w, l, p, _) in s["sports"][:MAX_SPORTS]]
        if len(s["sports"]) > MAX_SPORTS:
            lines.append(f"and {len(s['sports']) - MAX_SPORTS} more")
        fields.append({"name": "By sport", "value": "\n".join(lines), "inline": False})
    since = f"Bets placed since <t:{int(start)}:f>." if start else "All bets."
    return {"title": title, "url": SHEET_URL, "color": GREEN if s["pnl"] > 0 else RED if s["pnl"] < 0 else GREY,
            "description": f"{since} {s['unfilled']} never filled and don't count.", "fields": fields,
            "footer": {"text": "Paper bets. 1 unit is $100."}}


def result_line(r: dict) -> str:
    how = {1: "Won", 0: "Lost", 0.5: "Refunded"}.get(r["payout"], "Settled")
    return (f"**{how} {_cash(r['pnl'] or 0)}**: {_plain(bet_name(r))[:80]} at {_cents(r['my_price'])}, "
            f"${r['stake']:,.0f} ({(r['sport'] or '?').upper()}, {_plain(r['event_title'])[:90]})")


def message(rows: list[dict], fresh: list[dict], start: float, bankroll: float, daily: bool) -> dict:
    """The post: the bets that just settled, if any, and the record. Its first line is what a phone shows."""
    s = stats(rows, bankroll)
    total = f"{score(s)}, {_signed(s['pnl'] / UNIT, 2, 'u')} ({_cash(s['pnl'])})"
    embeds = []
    if fresh:
        lines = [result_line(r) for r in fresh[:MAX_LISTED]]
        if len(fresh) > MAX_LISTED:
            lines.append(f"and {len(fresh) - MAX_LISTED} more")
        made = sum(r["pnl"] or 0 for r in fresh)
        embeds.append({"title": f"{len(fresh)} bet{'s' if len(fresh) > 1 else ''} settled: {_cash(made)}",
                       "color": GREEN if made > 0 else RED if made < 0 else GREY, "description": "\n".join(lines)})
    embeds.append(record_embed(s, start, "Daily track record" if daily else "Track record"))
    return {"content": f"{'Daily record' if daily else 'Record'}: {total}", "embeds": embeds}


def _read(conn) -> tuple[list[dict], float, float]:
    if conn.execute("SELECT to_regclass('public.discord_record') IS NULL AS missing").fetchone()["missing"]:
        conn.execute(TABLE_SQL)
    prm = {r["key"]: float(r["value"]) for r in conn.execute(
        "SELECT key, value FROM model_params WHERE key IN ('paper_start', 'bankroll')")}
    rows = [dict(r) for r in conn.execute(BETS_SQL).fetchall()]
    conn.commit()
    return rows, prm.get("paper_start", 0), prm.get("bankroll", 10_000)


def _url(url: str | None) -> str:
    return (os.environ.get(SECRET, "") if url is None else url).strip()


def send_record(conn, url: str | None = None, http=None, sleep=time.sleep, now: datetime | None = None) -> dict:
    """Post what has settled and the day's summary, each once. Never raises: it mustn't stop the run that graded."""
    url = _url(url)
    if not url:
        return {"posted": False, "off": f"no {SECRET} secret"}
    try:
        rows, start, bankroll = _read(conn)
        fresh = [r for r in rows if is_settled(r) and not r["posted"]]
        local = (now or datetime.now(TORONTO)).astimezone(TORONTO)
        today = f"daily:{local:%Y-%m-%d}"
        daily = bool(rows) and local.hour >= DAILY_HOUR and conn.execute(
            "SELECT 1 FROM discord_record WHERE key = %s", (today,)).fetchone() is None
        conn.commit()
        if not fresh and not daily:
            return {"posted": False}
        post(url, message(rows, fresh, start, bankroll, daily), http, sleep, SECRET)
        conn.execute("INSERT INTO discord_record (key) SELECT unnest(%s::text[]) ON CONFLICT DO NOTHING",
                     ([r["token_id"] for r in fresh] + [today] * daily,))
        conn.commit()
        return {"posted": True, "settled": len(fresh), "daily": daily}
    except Exception as e:
        conn.rollback()
        error = str(e).replace(url, "[webhook]")[:200]
        log.warning("Discord record: %s", error)
        return {"posted": False, "error": error}


def send_now(conn, url: str | None = None, http=None) -> str:
    """The record as it stands (python -m sbmodel discordtest --record). Marks nothing as posted."""
    url = _url(url)
    if not url:
        return f"no {SECRET} secret: nothing sent"
    rows, start, bankroll = _read(conn)
    body = message(rows, [], start, bankroll, False)
    post(url, body, http, name=SECRET)
    return f"record sent: {body['content']}"
