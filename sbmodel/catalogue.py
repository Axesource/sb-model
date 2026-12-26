"""Sports market catalogue from Gamma, filled lazily for every condition id a tracked wallet trades."""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from psycopg.types.json import Jsonb

from . import config
from .client import PolymarketClient, parse_json_list

log = logging.getLogger(__name__)

_sport_codes: set[str] | None = None


def sport_codes(client: PolymarketClient) -> set[str]:
    global _sport_codes
    if _sport_codes is None:
        try:
            _sport_codes = {s["sport"].lower() for s in client.gamma_sports() if s.get("sport")}
        except Exception as e:  # catalogue still works without it
            log.warning("could not load /sports: %s", e)
            _sport_codes = set()
    return _sport_codes


def parse_ts(v) -> datetime | None:
    if not v:
        return None
    s = str(v).strip().replace(" ", "T", 1)
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    elif len(s) >= 3 and s[-3] in "+-" and s[-3:].lstrip("+-").isdigit() and ":" not in s[-3:]:
        s = s + ":00"  # "+00" -> "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def parse_market(m: dict, codes: set[str]) -> dict:
    events = m.get("events") or []
    ev = events[0] if events else {}
    slug = ev.get("slug") or m.get("slug") or ""
    prefix = slug.split("-", 1)[0].lower() if slug else None
    game_start = parse_ts(m.get("gameStartTime")) or (parse_ts(ev.get("startTime")) if m.get("sportsMarketType") else None)
    smt = m.get("sportsMarketType")
    is_game = bool(game_start) and (bool(smt) or (prefix in codes))
    outcomes = parse_json_list(m.get("outcomes"))
    tokens = [str(t) for t in parse_json_list(m.get("clobTokenIds"))]
    closed = bool(m.get("closed"))
    payouts = None
    if closed:
        prices = []
        for p in parse_json_list(m.get("outcomePrices")):
            try:
                prices.append(float(p))
            except (TypeError, ValueError):
                prices.append(None)
        # A settled market shows 1/0 (or 0.5/0.5 for a push). Anything else is not final yet.
        if prices and all(p is not None for p in prices):
            rounded = [1.0 if p >= 0.99 else 0.0 if p <= 0.01 else 0.5 if abs(p - 0.5) < 0.01 else None for p in prices]
            if all(r is not None for r in rounded):
                payouts = rounded
    fee = m.get("feeSchedule") or {}
    fee_rate = float(fee.get("rate") or 0) if m.get("feesEnabled") else 0.0
    line = m.get("line")
    return {
        "condition_id": m.get("conditionId"),
        "question": m.get("question"),
        "event_slug": slug,
        "event_title": ev.get("title"),
        "sport": prefix if is_game else None,
        "market_type": smt,
        "line": float(line) if isinstance(line, (int, float)) else None,
        "game_start": game_start,
        "is_game": is_game,
        "outcomes": outcomes,
        "token_ids": tokens,
        "neg_risk": bool(m.get("negRisk")),
        "fee_rate": fee_rate,
        "closed": closed and payouts is not None,
        "payouts": payouts,
    }


def placeholder(condition_id: str) -> dict:
    """A market Gamma didn't return: stored as non-game so we don't ask again."""
    return {"condition_id": condition_id, "question": None, "event_slug": None, "event_title": None,
            "sport": None, "market_type": None, "line": None, "game_start": None, "is_game": False,
            "outcomes": [], "token_ids": [], "neg_risk": None, "fee_rate": 0, "closed": False, "payouts": None}


UPSERT = """
INSERT INTO markets (condition_id, question, event_slug, event_title, sport, market_type, line, game_start,
                     is_game, outcomes, neg_risk, fee_rate, closed, payouts, updated_at)
VALUES (%(condition_id)s, %(question)s, %(event_slug)s, %(event_title)s, %(sport)s, %(market_type)s, %(line)s,
        %(game_start)s, %(is_game)s, %(outcomes_j)s, %(neg_risk)s, %(fee_rate)s, %(closed)s,
        %(payouts)s, now())
ON CONFLICT (condition_id) DO UPDATE SET
    question = EXCLUDED.question, event_slug = EXCLUDED.event_slug, event_title = EXCLUDED.event_title,
    sport = EXCLUDED.sport, market_type = EXCLUDED.market_type, line = EXCLUDED.line,
    game_start = EXCLUDED.game_start, is_game = EXCLUDED.is_game, outcomes = EXCLUDED.outcomes,
    neg_risk = EXCLUDED.neg_risk, fee_rate = EXCLUDED.fee_rate,
    closed = EXCLUDED.closed, payouts = EXCLUDED.payouts, updated_at = now()
"""


def is_stored_kind(m: dict) -> bool:
    """Only sides and totals of sports games are stored: nothing else is scored or priced."""
    return bool(m.get("condition_id")) and bool(m.get("is_game")) and m.get("market_type") in config.MAIN_LINES


def store_markets(conn, rows: list[dict]) -> None:
    rows = [r for r in rows if is_stored_kind(r)]
    toks = [(t, r["condition_id"], i, r["outcomes"][i] if i < len(r["outcomes"]) else None)
            for r in rows for i, t in enumerate(r["token_ids"])]
    with conn.cursor() as cur:
        cur.executemany(UPSERT, [{**r, "outcomes_j": Jsonb(r["outcomes"])} for r in rows])
        if toks:
            cur.executemany("""INSERT INTO tokens (token_id, condition_id, outcome_index, outcome)
                               VALUES (%s,%s,%s,%s) ON CONFLICT (token_id) DO NOTHING""", toks)


def ensure_markets(conn, client: PolymarketClient, condition_ids: set[str], refresh_unsettled: bool = False) -> int:
    """Fetch any condition ids we don't know yet (and, optionally, re-check unsettled games)."""
    if not condition_ids:
        return 0
    ids = list(condition_ids)
    known = {r["condition_id"]: r for r in conn.execute(
        "SELECT condition_id, closed, is_game, game_start FROM markets WHERE condition_id = ANY(%s)", (ids,))}
    now = datetime.now(timezone.utc)
    todo = [c for c in ids if c not in known or (
        refresh_unsettled and known[c]["is_game"] and not known[c]["closed"]
        and known[c]["game_start"] and known[c]["game_start"] < now)]
    codes = sport_codes(client)
    fetched = 0
    for i in range(0, len(todo), 40):
        batch = todo[i:i + 40]
        rows = [parse_market(m, codes) for m in client.gamma_markets(batch)]
        store_markets(conn, rows)
        conn.commit()
        fetched += len(rows)
    return fetched


def refresh_unsettled(conn, client: PolymarketClient) -> int:
    ids = {r["condition_id"] for r in conn.execute(
        """SELECT condition_id FROM markets WHERE is_game AND NOT closed AND game_start < now()
           AND game_start > now() - interval '30 days'""")}
    return ensure_markets(conn, client, ids, refresh_unsettled=True)


def refresh_started(conn, client: PolymarketClient, hours: float = 36) -> int:
    """Games of the next `hours` that Polymarket says have begun: some esports matches and small leagues start hours before the
    time they were listed with (a Dota match on Dec 26 by six). Their real start is stored, so that a scan doesn't take a game in
    play for one still to come. A game moved to another time in the future keeps the one we have until that has passed
    (refresh_unsettled), as the rules cap a game's stakes by its start."""
    ids = [r["condition_id"] for r in conn.execute(
        """SELECT condition_id FROM markets WHERE is_game AND NOT closed AND game_start > now()
           AND game_start < now() + make_interval(hours => %s)""", (hours,))]
    conn.commit()
    codes = sport_codes(client)
    with ThreadPoolExecutor(max_workers=config.WORKERS) as pool:
        got = list(pool.map(client.gamma_markets, (ids[i:i + 40] for i in range(0, len(ids), 40))))
    now = datetime.now(timezone.utc)
    begun = [r for r in (parse_market(m, codes) for ms in got for m in ms) if r["game_start"] and r["game_start"] <= now]
    store_markets(conn, begun)
    conn.commit()
    return len(begun)
