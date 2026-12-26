"""What our own price forecast reads from Polymarket's public feeds: the games' markets (Gamma) and every trade in them (Data
API). The live scan (sbmodel/forecast.py) and the weekly refit (sbmodel/forecast_store.py) both read them here, so the two see
the same thing. The study read the chain itself; on 180 settled markets the feed gave the same 79,757 fills
(research/calls/RESULTS.md)."""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from . import catalogue
from . import forecast_inputs as F
from .client import GAME_SLUG, PolymarketClient

MIN_VOLUME = 50               # what Gamma must show as bet on a market for its trades to be read
BATCH = 20                    # markets in one request, the most the feed takes


def reads(sport: str | None, market_type: str | None, event_slug: str | None) -> bool:
    """Whether the forecast reads this kind of market. As in the study it leaves out Polymarket's "- More Markets" events (soccer's
    totals and spreads, and both teams to score), the few games whose slug has something after the date (the second match of
    two teams in one day), and table tennis."""
    return market_type in F.TYPES and bool(GAME_SLUG.search(event_slug or "")) and not (sport or "").startswith("setka")


def _leg(m: dict, r: dict) -> int | None:
    """0 home, 1 draw, 2 away: which of a game's three Yes/No prices this is (Gamma's groupItemThreshold)."""
    if r["market_type"] != "moneyline" or r["outcomes"][0] != "Yes":
        return None
    try:
        leg = int(float(m.get("groupItemThreshold")))
    except (TypeError, ValueError):
        return None
    return leg if leg in (0, 1, 2) else None


def markets(client: PolymarketClient, after: int, until: int, closed: tuple = (False,)) -> list[dict]:
    """The scored markets of the games that start after `after` and up to `until` (epoch seconds), as
    forecast_inputs.describe wants them, with their tokens and, once settled, what they paid. closed: open markets, settled
    ones, or both. A market's end date is its game's start or up to a week after it, so the dates asked for are wider than the
    games."""
    codes = catalogue.sport_codes(client)
    since, to = (datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                 for t in (after - 86400, until + 10 * 86400))
    jobs = [(k, c) for k in F.TYPES for c in closed]
    with ThreadPoolExecutor(len(jobs)) as pool:
        got = list(pool.map(lambda j: client.gamma_sports_markets(j[0], since, to, MIN_VOLUME, closed=j[1]), jobs))
    out = {}
    for m in (m for ms in got for m in ms):
        r = catalogue.parse_market(m, codes)
        if (not catalogue.is_stored_kind(r) or not reads(r["sport"], r["market_type"], r["event_slug"]) or len(r["token_ids"]) != 2
                or len(r["outcomes"]) != 2):
            continue
        gs = int(r["game_start"].timestamp())
        if after < gs <= until:
            out[r["condition_id"]] = {
                "cond": r["condition_id"], "ev": r["event_slug"], "sport": r["sport"], "mt": r["market_type"], "line": r["line"],
                "o0": r["outcomes"][0], "o1": r["outcomes"][1], "leg": _leg(m, r), "gs": gs, "pay0": r["payouts"][0] if r["payouts"] else None,
                "tokens": r["token_ids"], "title": r["event_title"], "question": r["question"]}
    return sorted(out.values(), key=lambda m: (m["ev"], m["cond"]))


def trades(client: PolymarketClient, ms: list[dict], until: int | None = None, workers: int = 8) -> list[tuple]:
    """Every order filled in these markets before their start (and up to `until`), sorted by market and then in the order they
    happened: (the market's place in ms, time, whether it took the price or was resting, whether it bought, the outcome 0 or 1,
    price, shares, wallet)."""
    place = {t: (i, k) for i, m in enumerate(ms) for k, t in enumerate(m["tokens"])}

    def read(batch: list[dict], taker_only: bool) -> list[tuple]:
        out = []
        for x in client.market_trades([m["cond"] for m in batch], taker_only):
            where, ts = place.get(str(x.get("token_id"))), int(x["timestamp"])
            if where is None or ts >= ms[where[0]]["gs"] or (until is not None and ts > until):
                continue
            out.append((*where, ts, x.get("side") == "BUY", float(x.get("price") or 0), float(x.get("size") or 0),
                        (x.get("proxy_wallet") or "").lower(), x.get("transaction_hash")))
        return out

    def one(batch: list[dict]) -> list[tuple]:
        rows, took, out = read(batch, False), Counter(read(batch, True)), []   # the takers second, so none is missed
        for x in reversed(rows):                                              # the feed is newest first
            taker = took[x] > 0
            took[x] -= taker
            i, k, ts, buy, price, size, wallet, _ = x
            if size > 0 and .001 <= price <= .9995:
                out.append((i, ts, taker, buy, k, price, size, wallet))
        return out
    batches = [ms[i:i + BATCH] for i in range(0, len(ms), BATCH)]
    with ThreadPoolExecutor(workers) as pool:
        got = [x for part in pool.map(one, batches) for x in part]
    return sorted(got, key=lambda x: (x[0], x[1]))                             # stable: trades of one second keep their order
