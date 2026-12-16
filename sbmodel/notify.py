"""Phone alerts for new bets (Hasan, Dec 16: "I am not getting notified when a new limit order is placed").

Until Dec 16 the only alerts were messages a Claude scheduled task posted in the project at its own times
(alerts.sql): a bet logged by a run between them waited for the next one, and a bet whose game started first was
never sent at all (two $100 bets on Dec 15). So the run that logs a bet now pushes it to Hasan's phone itself,
right after the paper log (sbmodel.dashboard.refresh), through ntfy (https://ntfy.sh): a free phone app that
shows whatever is sent to a topic it subscribes to. The topic acts as a password: Hasan picks one only he knows
and stores it as the NTFY_TOPIC secret. With no topic set nothing is sent.

Off for now: on Dec 16 Hasan chose to keep the alerts in Claude, so no topic is set. Each staked bet is pushed
once (bet_pushes), on a game that hasn't started. A push that fails is tried again by
the next run, and one that went out is never sent twice. The scheduled task's posts in the project go on as before.
The topic goes in the request body, never the address, so an error message can't show it.
"""
from __future__ import annotations

import logging
import os

import httpx

log = logging.getLogger(__name__)

NTFY_URL = os.environ.get("NTFY_URL") or "https://ntfy.sh"
# A tap on an alert opens the bets sheet in Claude (the artifact "SB Model bets").
SHEET_URL = os.environ.get("BETS_SHEET_URL") or "https://claude.ai/artifact/1DdMZwkdnRkSsSpa9FiXxU"
MAX_SINGLE = 6   # a run that logs more new bets than this sends them as one list

# The staked bets not pushed yet, on games still to start, claimed in the caller's transaction: commit once sent.
CLAIM_SQL = """
WITH fresh AS (
    INSERT INTO bet_pushes (token_id)
    SELECT p.token_id FROM paper_picks p
    WHERE p.is_pick AND p.stake > 0 AND p.game_start > now()
    ON CONFLICT (token_id) DO NOTHING
    RETURNING bet_pushes.token_id
)
SELECT b.token_id, b.sport, b.game, b.bet, b.order_type, b.price_c, b.max_c, b.stake, b.confidence, b.edge_pts,
       b.model_pct, b.market_pct, b.backed_by, b.against,
       to_char(p.game_start AT TIME ZONE 'America/Toronto', 'Dy FMHH12:MI AM') AS starts_local
FROM fresh
JOIN dash.bets b ON b.token_id = fresh.token_id
JOIN paper_picks p ON p.token_id = fresh.token_id
ORDER BY p.game_start, b.game, b.bet
"""


def _num(v, digits: int = 1) -> str:
    """43.0 -> '43', 44.5 -> '44.5'; a blank as '?'."""
    if v is None:
        return "?"
    text = f"{float(v):.{digits}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _money(v) -> str:
    return "?" if v is None else f"${float(v):,.0f}"


def describe(r: dict) -> tuple[str, str]:
    """One bet as an alert: (title, body)."""
    how = ("Limit buy at " if r["order_type"] == "Limit" else "Buy at ") + _num(r["price_c"]) + "¢"
    if r.get("max_c") is not None:
        how += f" (max {_num(r['max_c'])}¢)"
    lines = [
        f"{r['sport'] or ''} · {r['game']} · {r['starts_local']}".strip(" ·"),
        f"{how}, {_money(r['stake'])} stake, confidence {_num(r['confidence'], 0)}/100",
        f"Model {_num(r['model_pct'])}% vs market {_num(r['market_pct'])}%, edge {_num(r['edge_pts'])} pts",
    ]
    if r.get("backed_by"):
        lines.append(f"Backed by {r['backed_by']}")
    if r.get("against"):
        lines.append(f"Against: {r['against']}")
    if r["order_type"] == "Limit":
        lines.append("A limit order counts only if the price trades down to it before the start.")
    return f"New bet: {r['bet']}, {_money(r['stake'])}", "\n".join(lines)


def describe_many(rows: list[dict]) -> tuple[str, str]:
    """Several bets as one alert."""
    lines = [f"{r['bet']} ({r['sport']}, {r['game']}, {r['starts_local']}): {_num(r['price_c'])}¢, "
             f"{_money(r['stake'])}, confidence {_num(r['confidence'], 0)}/100" for r in rows]
    return f"{len(rows)} new bets", "\n".join(lines)


def send(topic: str, title: str, message: str, http=None, priority: int = 4, tags=("moneybag",)) -> None:
    """Publish one notification to the topic (ntfy's JSON form: the topic travels in the body)."""
    client = http or httpx
    r = client.post(NTFY_URL, json={"topic": topic, "title": title, "message": message, "priority": priority,
                                    "tags": list(tags), "click": SHEET_URL},
                    headers={"User-Agent": "sb-model/0.1"}, timeout=20)
    if r.status_code >= 300:
        raise RuntimeError(f"ntfy answered {r.status_code}: {r.text[:200]}")


def push_new_bets(conn, topic: str | None = None, http=None) -> dict:
    """Push each new staked bet once. Never raises: an alert that fails mustn't stop the run that logged the bet."""
    topic = os.environ.get("NTFY_TOPIC", "") if topic is None else topic
    if not topic:
        return {"pushed": 0, "off": "no NTFY_TOPIC secret"}
    try:
        rows = [dict(r) for r in conn.execute(CLAIM_SQL).fetchall()]
    except Exception as e:
        conn.rollback()
        log.warning("bet alerts: %s", e)
        return {"pushed": 0, "error": str(e)[:200]}
    if not rows:
        conn.commit()
        return {"pushed": 0}
    groups = [[r] for r in rows] if len(rows) <= MAX_SINGLE else [rows]
    sent: list[str] = []
    error = None
    for g in groups:
        try:
            title, body = describe(g[0]) if len(g) == 1 else describe_many(g)
            send(topic, title, body, http)
        except Exception as e:
            error = str(e)[:200]
            break
        sent += [r["token_id"] for r in g]
    try:
        unsent = [r["token_id"] for r in rows if r["token_id"] not in sent]
        if unsent:  # the next run tries these again
            conn.execute("DELETE FROM bet_pushes WHERE token_id = ANY(%s)", (unsent,))
        conn.commit()
    except Exception as e:
        conn.rollback()
        log.warning("bet alerts: %s", e)
        return {"pushed": len(sent), "error": str(e)[:200]}
    if error:
        log.warning("bet alerts: %d of %d not sent: %s", len(rows) - len(sent), len(rows), error)
        return {"pushed": len(sent), "unsent": len(rows) - len(sent), "error": error}
    return {"pushed": len(sent)}


def send_test(topic: str | None = None, http=None) -> str:
    """One test alert, to check the phone gets them (python -m sbmodel notifytest)."""
    topic = os.environ.get("NTFY_TOPIC", "") if topic is None else topic
    if not topic:
        return "no NTFY_TOPIC secret: nothing sent"
    send(topic, "SB Model alerts are on",
         "Each new bet the model logs will show up here within a minute of the scan that logs it. "
         "Tap an alert to open the bets sheet.", http, priority=3, tags=("white_check_mark",))
    return "test alert sent"
