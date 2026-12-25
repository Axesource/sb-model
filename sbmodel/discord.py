"""A Discord message for every new bet (Hasan, Dec 25: "can I setup a discord bot for every new bet").

The run that logs a bet sends it, right after Hasan's rules decide (sbmodel.dashboard.refresh), so a bet found by
GitHub's own scans goes out at once too. It goes through a webhook of one Discord channel: messages only go one way, so
no bot account is needed. The webhook's address works as a password (whoever has it can post in the channel): it is the
repository secret DISCORD_WEBHOOK_URL, and nothing here prints it, since this repository's run logs are public. Without
the secret nothing is sent.

Each bet is sent once (discord_alerts), and one that couldn't be sent is tried again by the next run. A bet that was
sent and is then cancelled on injury news gets a second message. The first run with the secret marks the bets already
logged as handled, so only the ones after the switch-on are sent. The messages the Claude scheduled task posts in the project keep their own list (rule_alerts) and go on as before.
"""
from __future__ import annotations

import logging
import os
import re
import time

import httpx

from .notify import SHEET_URL, _money, _num

log = logging.getLogger(__name__)

URL_SHAPE = re.compile(r"https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d+/[\w-]+")
PER_MESSAGE = 4        # Discord takes 10 embeds a message, but only 6,000 characters over all of them
MAX_WAIT_S = 30        # the longest wait Discord may ask for (429) before the bets are left to the next run
GREEN, RED = 0x2ECC71, 0xE74C3C

KINDS = {"moneyline": "moneyline", "spreads": "spread", "totals": "total", "child_moneyline": "map winner",
         "map_handicap": "map handicap", "both_teams_to_score": "both teams to score"}

# schema.sql has the table too; a scan can come before the nightly that applies it.
TABLE_SQL = """
CREATE TABLE IF NOT EXISTS discord_alerts (token_id text PRIMARY KEY, sent_at timestamptz, cancel_sent_at timestamptz);
ALTER TABLE discord_alerts ENABLE ROW LEVEL SECURITY;
"""

# At the switch-on: the bets logged before this run count as handled (no sent_at), and aren't sent.
SEED_SQL = """
INSERT INTO discord_alerts (token_id)
SELECT token_id FROM rule_picks
WHERE verdict = 'BET' AND decided_at < now() - interval '30 minutes' AND NOT EXISTS (SELECT 1 FROM discord_alerts)
"""

# Buys that were sent and have been cancelled since (rules.check_open).
CANCELLED_SQL = """
SELECT r.* FROM rule_picks r JOIN discord_alerts d ON d.token_id = r.token_id
WHERE r.verdict = 'BET' AND r.check_code = 'cancelled' AND d.sent_at IS NOT NULL AND d.cancel_sent_at IS NULL
ORDER BY r.game_start, r.event_title, r.question
"""

# The staked bets not sent yet. One whose game has just started still goes out, so a failed send isn't lost.
NEW_SQL = """
SELECT r.* FROM rule_picks r
WHERE r.verdict = 'BET' AND r.stake > 0 AND r.check_code IS DISTINCT FROM 'cancelled'
  AND (r.game_start > now() OR r.decided_at > now() - interval '2 hours')
  AND NOT EXISTS (SELECT 1 FROM discord_alerts d WHERE d.token_id = r.token_id)
ORDER BY r.game_start, r.event_title, r.question
"""


class _HideWebhook(logging.Filter):
    """httpx logs the address of every request; a webhook's address is a password."""

    def filter(self, record):
        return "/webhooks/" not in record.getMessage()


logging.getLogger("httpx").addFilter(_HideWebhook())


def _plain(text) -> str:
    """Names as they are, whatever Discord's markdown makes of their characters."""
    return re.sub(r"([\\*_~`|>\[\]#])", r"\\\1", str(text or ""))


def _cents(p) -> str:
    return "?" if p is None else _num(100 * p) + "¢"


def bet_name(r: dict) -> str:
    """The side in words, as the alerts in the project name it (claim_rule_alerts in alerts.sql)."""
    outcome, question, kind = r["outcome"] or "?", r["question"] or "", r["market_type"]
    if kind in ("spreads", "map_handicap"):
        m = re.search(r"\(([-+]?[0-9.]+)\)", question)
        if m:
            line = float(m[1]) if outcome in question else -float(m[1])
            return f"{outcome} {'+' if line > 0 else '−' if line < 0 else ''}{abs(line):g}"
    if kind == "totals":
        return outcome if r["line"] is None else f"{outcome} {r['line']:g}"
    if kind == "both_teams_to_score":
        return f"Both teams to score: {outcome}"
    if re.match(r"Will .* end in a draw", question, re.I):
        return "Draw" if outcome == "Yes" else "No draw"
    m = re.match(r"Will (.*?) win", question, re.I)
    if m:
        return m[1] + (" to win" if outcome == "Yes" else " not to win")
    return f"{outcome} to win"


def embed(r: dict) -> dict:
    """One bet as a Discord embed. <t:...> shows the start in the reader's own time zone."""
    start = int(r["game_start"].timestamp())
    sport = (r["sport"] or "?").upper()
    clv = r["bettor_avg_clv"]
    bettor = f"{_plain(r['bettor'] or '?')}: {r['bettor_bets'] or 0} {sport} " \
             f"{KINDS.get(r['market_type'], _plain(r['market_type']))} bets"
    if clv is not None:
        bettor += f", CLV {'+' if clv >= 0 else '−'}{abs(100 * clv):.1f}%"
    fields = [("Limit buy at", _cents(r["my_price"])),
              ("Stake", f"{_money(r['stake'])} ({_num(r['stake'] / 100, 2)} units)"),
              ("Confidence", "?" if r["confidence"] is None else f"{r['confidence']:.0f}/100"),
              ("Bettor's price", _cents(r["bettor_price"])),
              ("Fair price", _cents(r["fair_price"])),
              ("Edge", "?" if r["edge"] is None else f"{100 * r['edge']:.1f}%")]
    fields = [{"name": n, "value": v, "inline": True} for n, v in fields]
    fields.append({"name": "Bettor", "value": bettor[:300], "inline": False})
    if r["against"]:
        fields.append({"name": "Against", "value": _plain(r["against"])[:200], "inline": False})
    return {"title": f"New bet: {bet_name(r)}"[:256], "url": SHEET_URL, "color": GREEN,
            "description": f"{sport} · {_plain(r['event_title'])[:300]}\nStarts <t:{start}:f> (<t:{start}:R>)",
            "fields": fields,
            "footer": {"text": "Paper bet. It counts only if the price trades down to the limit before the start."}}


def headline(rows: list[dict]) -> str:
    """The text above the embeds, which is what a phone notification shows."""
    if len(rows) > 1:
        return f"{len(rows)} new bets"
    r = rows[0]
    return f"New bet: {_plain(bet_name(r))} at {_cents(r['my_price'])}, {_money(r['stake'])}"


def cancelled(r: dict) -> dict:
    """A cancelled buy as a message."""
    news = (r["decided_by"] or "").partition("it went in: ")[2]
    return {"content": f"Cancelled: {_plain(bet_name(r))} at {_cents(r['my_price'])}, {_money(r['stake'])}",
            "embeds": [{"title": f"Cancelled: {bet_name(r)}"[:256], "url": SHEET_URL, "color": RED,
                        "description": f"{(r['sport'] or '?').upper()} · {_plain(r['event_title'])[:300]}\n"
                                       f"The buy hadn't filled. Injury news since it went in: "
                                       f"{_plain(news)[:1500] or 'see the bets sheet'}"}]}


def post(url: str, body: dict, http=None, sleep=time.sleep, name: str = "DISCORD_WEBHOOK_URL") -> None:
    """Send one message. An error says what went wrong without the address."""
    if not URL_SHAPE.fullmatch(url):
        raise RuntimeError(f"{name} isn't a Discord webhook address")
    body = {"username": "SB Model", "allowed_mentions": {"parse": []}, **body}
    for last in (False, True):
        try:
            r = (http or httpx).post(url, json=body, headers={"User-Agent": "sb-model/0.1"}, timeout=20)
        except httpx.HTTPError as e:
            raise RuntimeError(f"Discord not reached ({type(e).__name__})") from None
        if r.status_code < 300:
            return
        if r.status_code == 429 and not last:
            try:
                wait = float(r.json()["retry_after"])
            except (ValueError, KeyError, TypeError):
                wait = 2.0
            if wait <= MAX_WAIT_S:
                sleep(wait)
                continue
        hint = " (the webhook was deleted, or its address is wrong)" if r.status_code in (401, 404) else ""
        raise RuntimeError(f"Discord answered {r.status_code}{hint}")


def _url(url: str | None) -> str:
    return (os.environ.get("DISCORD_WEBHOOK_URL", "") if url is None else url).strip()


def send_new_bets(conn, url: str | None = None, http=None, sleep=time.sleep) -> dict:
    """Send each new bet once. Never raises: an alert that fails mustn't stop the run that logged the bet."""
    url = _url(url)
    if not url:
        return {"sent": 0, "off": "no DISCORD_WEBHOOK_URL secret"}
    sent, rows = 0, []
    try:
        if conn.execute("SELECT to_regclass('public.discord_alerts') IS NULL AS missing").fetchone()["missing"]:
            conn.execute(TABLE_SQL)
        conn.execute(SEED_SQL)
        rows = [dict(r) for r in conn.execute(NEW_SQL).fetchall()]
        conn.commit()
        for i in range(0, len(rows), PER_MESSAGE):
            some = rows[i:i + PER_MESSAGE]
            post(url, {"content": headline(some), "embeds": [embed(r) for r in some]}, http, sleep)
            # Marked right after its message, so a later one that fails doesn't send this one again.
            conn.execute("INSERT INTO discord_alerts (token_id, sent_at) SELECT unnest(%s::text[]), now()",
                         ([r["token_id"] for r in some],))
            conn.commit()
            sent += len(some)
        dropped = [dict(r) for r in conn.execute(CANCELLED_SQL).fetchall()]
        conn.commit()
        for r in dropped:
            post(url, cancelled(r), http, sleep)
            conn.execute("UPDATE discord_alerts SET cancel_sent_at = now() WHERE token_id = %s", (r["token_id"],))
            conn.commit()
    except Exception as e:
        conn.rollback()
        error = str(e).replace(url, "[webhook]")[:200]
        log.warning("Discord alerts: %d of %d sent: %s", sent, len(rows), error)
        return {"sent": sent, "unsent": len(rows) - sent, "error": error}
    return {"sent": sent, **({"cancelled": len(dropped)} if dropped else {})}


def send_test(url: str | None = None, http=None) -> str:
    """One test message (python -m sbmodel discordtest)."""
    url = _url(url)
    if not url:
        return "no DISCORD_WEBHOOK_URL secret: nothing sent"
    post(url, {"content": "SB Model alerts are on. Each new bet will show up here when the scan that finds it logs it."},
         http)
    return "test message sent"


def send_last(conn, url: str | None = None, http=None) -> str:
    """The latest bet again, saying what has become of it (python -m sbmodel discordtest --last). Changes no record."""
    url = _url(url)
    if not url:
        return "no DISCORD_WEBHOOK_URL secret: nothing sent"
    r = conn.execute("""SELECT *, game_start <= now() AS started FROM rule_picks WHERE verdict = 'BET' AND stake > 0
                        ORDER BY decided_at DESC LIMIT 1""").fetchone()
    conn.commit()
    if r is None:
        return "no bets yet: nothing sent"
    e, off = embed(r), r["check_code"] == "cancelled"
    news = (r["decided_by"] or "").partition("it went in: ")[2]
    status = (f"Cancelled before it filled. Injury news: {_plain(news)[:800] or 'see the bets sheet'}" if off
              else "Filled" if r["filled"] else "Never filled" if r["started"] else "Waiting for its price")
    e["title"] = f"Last bet{' (CANCELLED)' if off else ''}: {bet_name(r)}"[:256]
    e["color"] = RED if off else GREEN
    e["fields"].insert(0, {"name": "Status", "value": status, "inline": False})
    post(url, {"content": f"Last bet placed{', since CANCELLED' if off else ''}: {_plain(bet_name(r))} at "
                          f"{_cents(r['my_price'])}, {_money(r['stake'])}", "embeds": [e]}, http)
    return f"last bet sent: {bet_name(r)}, {r['event_title']}, decided {r['decided_at']:%Y-%m-%d %H:%M} UTC ({status})"
