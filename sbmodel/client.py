"""Polymarket Data API v2 + Gamma + CLOB order book client with per-endpoint rate limits, retries and cursor paging."""
from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
from typing import Any, Iterator

import httpx

from . import config

log = logging.getLogger(__name__)

GAME_SLUG = re.compile(r"-\d{4}-\d{2}-\d{2}$")

# Published limits are per 10 s; we stay at ~70% of them.
LIMITS = {
    "/v2/positions": 140,
    "/v2/prices-history": 180,
    "/v2/holders": 200,
    "/v2/trades": 200,
    "/v2/activity": 100,
    "/v2/leaderboard": 60,
    "gamma": 300,
    "/markets/keyset": 200,
    "/book": 300,
    "/books": 100,
    "default": 60,
}


class RateLimiter:
    def __init__(self, per_10s: int):
        self.rate = per_10s / 10.0
        self.capacity = max(1.0, per_10s / 5.0)
        self.tokens = self.capacity
        self.t = time.monotonic()
        self.lock = threading.Lock()

    def acquire(self):
        while True:
            with self.lock:
                now = time.monotonic()
                self.tokens = min(self.capacity, self.tokens + (now - self.t) * self.rate)
                self.t = now
                if self.tokens >= 1:
                    self.tokens -= 1
                    return
                wait = (1 - self.tokens) / self.rate
            time.sleep(wait)


class PolymarketClient:
    def __init__(self, timeout: float = 30.0):
        self.http = httpx.Client(timeout=timeout, headers={"User-Agent": "sb-model/0.1"})
        self.limiters = {k: RateLimiter(v) for k, v in LIMITS.items()}
        self.calls = 0

    # ---- low level -------------------------------------------------------
    def _limiter(self, base: str, path: str) -> RateLimiter:
        if base == config.GAMMA_API and path not in self.limiters:
            return self.limiters["gamma"]
        return self.limiters.get(path, self.limiters["default"])

    def get(self, base: str, path: str, params: Any = None, body: Any = None) -> Any:
        """A GET, or with a body a POST (the order books of many tokens at once, which only reads)."""
        lim = self._limiter(base, path)
        for attempt in range(6):
            lim.acquire()
            self.calls += 1
            try:
                r = self.http.get(base + path, params=params) if body is None else self.http.post(base + path, json=body)
            except httpx.HTTPError as e:
                log.warning("GET %s failed (%s), retry %d", path, e, attempt)
                time.sleep(2 ** attempt + random.random())
                continue
            if r.status_code == 429 or r.status_code >= 500:
                retry_after = float(r.headers.get("retry-after", 0) or 0)
                time.sleep(max(retry_after, 2 ** attempt) + random.random())
                continue
            if r.status_code >= 400:
                raise httpx.HTTPStatusError(f"{r.status_code} {path} {r.text[:300]}", request=r.request, response=r)
            return r.json()
        raise RuntimeError(f"gave up on {path} {params}")

    def data(self, path: str, **params) -> Any:
        return self.get(config.DATA_API, path, {k: v for k, v in params.items() if v is not None})

    def paged(self, path: str, max_rows: int | None = None, **params) -> Iterator[dict]:
        """Yield rows across cursor pages of a Data API v2 list endpoint."""
        n = 0
        cursor = None
        while True:
            q = dict(params)
            if cursor:
                q = {k: v for k, v in q.items() if k not in ("limit",)}
                q["cursor"] = cursor
            body = self.data(path, **q)
            rows = body.get("data") or []
            for row in rows:
                yield row
                n += 1
                if max_rows and n >= max_rows:
                    return
            pag = body.get("pagination") or {}
            cursor = pag.get("next_cursor")
            if not pag.get("has_more") or not cursor or not rows:
                return

    def gamma(self, path: str, params: Any = None) -> Any:
        return self.get(config.GAMMA_API, path, params)

    def book(self, token_id: str) -> dict:
        """One outcome token's CLOB order book: bids and asks as [{"price": "0.51", "size": "120.5"}, ...]."""
        return self.get(config.CLOB_API, "/book", {"token_id": token_id})

    def books(self, token_ids: list[str]) -> list[dict]:
        """The order books of many outcome tokens, 200 a call, as /book gives them (asset_id names the token)."""
        out = []
        for i in range(0, len(token_ids), 200):
            out += self.get(config.CLOB_API, "/books", body=[{"token_id": t} for t in token_ids[i:i + 200]]) or []
        return out

    # ---- endpoints -------------------------------------------------------
    def leaderboard(self, time_period: str, sort_by: str, limit: int) -> list[dict]:
        return list(self.paged("/v2/leaderboard", max_rows=limit, category="sports",
                               time_period=time_period, sort_by=sort_by, limit=min(limit, 1000)))

    def activity(self, wallet: str, start: int, max_rows: int) -> Iterator[dict]:
        return self.paged("/v2/activity", max_rows=max_rows, user=wallet, type="TRADE",
                          start=max(start, 1), sort_by="TIMESTAMP", sort_direction="ASC", limit=1000)

    def event_trades(self, event_id: str, min_usdc: float, max_rows: int = 5000) -> Iterator[dict]:
        return self.paged("/v2/trades", max_rows=max_rows, event_id=event_id, filter_type="CASH",
                          filter_amount=min_usdc, limit=1000)

    def market_trades(self, condition_ids: list[str], taker_only: bool) -> Iterator[dict]:
        """Every trade in up to 20 markets, newest first: one row for each order that took a price, and unless taker_only one
        for each resting order it hit too. A URL's answer is cached for 5 minutes, so each read adds its own time."""
        return self.paged("/v2/trades", condition=",".join(condition_ids), taker_only=str(taker_only).lower(), limit=1000,
                          _=time.time_ns())

    def price_history(self, token_id: str, start: int, end: int, bucket_seconds: int) -> list[dict]:
        return list(self.paged("/v2/prices-history", token_id=token_id, start=start, end=end,
                               bucket_seconds=bucket_seconds))

    def positions(self, wallet: str, condition_ids: list[str], status: str) -> list[dict]:
        return list(self.paged("/v2/positions", user=wallet, condition=",".join(condition_ids),
                               status=status, limit=1000))

    def positions_since(self, wallet: str, status: str, start: int, max_rows: int) -> Iterator[dict]:
        """A wallet's positions in one status whose last trade or redemption is at or after start."""
        return self.paged("/v2/positions", max_rows=max_rows, user=wallet, status=status, start=max(start, 1),
                          limit=1000)

    def activity_in(self, wallet: str, condition_ids: list[str], start: int) -> Iterator[dict]:
        """A wallet's trades in up to 20 markets, oldest first."""
        return self.paged("/v2/activity", user=wallet, type="TRADE", condition=",".join(condition_ids),
                          start=max(start, 1), sort_by="TIMESTAMP", sort_direction="ASC", limit=1000)

    def gamma_markets(self, condition_ids: list[str]) -> list[dict]:
        """Gamma hides closed markets unless closed=true: ask for closed ones first (most of them),
        then open ones only for ids still missing."""
        out = {}
        todo = list(condition_ids)
        for closed in ("true", "false"):
            if not todo:
                break
            params = [("condition_ids", c) for c in todo]
            params += [("closed", closed), ("limit", str(len(todo) + 10))]
            for m in self.gamma("/markets", params) or []:
                out[m.get("conditionId")] = m
            todo = [c for c in todo if c not in out]
        return list(out.values())

    def gamma_sports_markets(self, kind: str, since_iso: str, until_iso: str, min_volume: float, closed: bool = False) -> list[dict]:
        """The open (or closed) markets of one sports bet type that end between two times and have traded this much, each with
        its event."""
        out, cursor = [], None
        while True:
            body = self.gamma("/markets/keyset", {"closed": str(closed).lower(), "sports_market_types": kind, "volume_num_min": min_volume,
                                                  "end_date_min": since_iso, "end_date_max": until_iso, "limit": 100,
                                                  **({"after_cursor": cursor} if cursor else {})}) or {}
            rows, cursor = body.get("markets") or [], body.get("next_cursor")
            out += rows
            if not cursor or not rows:
                return out

    def gamma_sports(self) -> list[dict]:
        return self.gamma("/sports") or []

    def gamma_big_closed_events(self, since_iso: str, until_iso: str, limit: int) -> list[dict]:
        """Biggest settled single games (slug ends in a date), skipping season-long futures."""
        out, offset = [], 0
        while len(out) < limit and offset < limit * 4:
            page = self.gamma("/events", {"tag_slug": "sports", "closed": "true", "end_date_min": since_iso,
                                          "end_date_max": until_iso, "order": "volume", "ascending": "false",
                                          "limit": 50, "offset": offset}) or []
            out += [e for e in page if GAME_SLUG.search(e.get("slug") or "")]
            if len(page) < 50:
                break
            offset += len(page)
        return out[:limit]


def parse_json_list(v) -> list:
    if v is None:
        return []
    if isinstance(v, list):
        return v
    try:
        return json.loads(v)
    except (TypeError, ValueError):
        return []
