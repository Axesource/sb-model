"""Tonight's scan: the open positions of every tracked wallet with a clear record, in any sport.

Read-only: nothing is written to the database. Run with `python -m sbmodel.scan`.
Wallets: every tail and fade from the latest scores, plus large clearly winning and clearly losing
records. For each one it reads the open positions from the Data API, keeps games that have not
started and start within SCAN_HOURS_AHEAD hours, and prints one JSON line per market ("@@ " prefix)
with the money each group holds on each side and the wallets behind it.
"""
from __future__ import annotations

import logging
import os
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from . import db
from .catalogue import parse_ts
from .client import PolymarketClient, parse_json_list
from .today import GAME_SLUG, out

HOURS_AHEAD = float(os.environ.get("SCAN_HOURS_AHEAD", 30))
MIN_VALUE = float(os.environ.get("SCAN_MIN_VALUE", 25))
MAX_WINNERS = int(os.environ.get("SCAN_MAX_WINNERS", 200))
MAX_LOSERS = int(os.environ.get("SCAN_MAX_LOSERS", 150))


def fnum(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def group_of(s: dict) -> str | None:
    role = s["role"]
    if role == "excluded":
        return None
    if role in ("tail", "fade"):
        return role
    roi, pnl, n = fnum(s["roi"]), fnum(s["pnl"]) or 0.0, s["n_settled"] or 0
    if roi is None:
        return None
    if n >= 200 and roi >= 0.04 and pnl >= 20000:
        return "winner"
    if n >= 100 and roi <= -0.08 and pnl <= -20000:
        return "loser"
    return None


def pick(p: dict, *keys):
    for k in keys:
        v = p.get(k)
        if v not in (None, ""):
            return v
    return None


class Positions:
    """Open positions for one wallet; finds which endpoint shape works on the first call."""

    MODES = [("/v2/positions", {"status": "OPEN", "limit": 500}),
             ("/v2/positions", {"limit": 500}),
             ("/positions", {"sizeThreshold": 1, "limit": 500, "redeemable": "false"})]

    def __init__(self, client: PolymarketClient):
        self.client = client
        self.mode: int | None = None

    def _call(self, i: int, wallet: str) -> list[dict]:
        path, params = self.MODES[i]
        if path.startswith("/v2/"):
            return list(self.client.paged(path, max_rows=3000, user=wallet, **params))
        body = self.client.data(path, user=wallet, **params)
        return body if isinstance(body, list) else (body or {}).get("data") or []

    def get(self, wallet: str) -> list[dict]:
        if self.mode is not None:
            return self._call(self.mode, wallet)
        errors, empty = [], False
        for i in range(len(self.MODES)):
            try:
                rows = self._call(i, wallet)
            except Exception as e:
                errors.append(f"{self.MODES[i][0]} {self.MODES[i][1]}: {str(e)[:200]}")
                continue
            if not rows:  # an empty answer does not prove the shape works: try the next one
                empty = True
                continue
            self.mode = i
            out("diag", what="positions_mode", mode=self.MODES[i], errors=errors,
                sample_keys=sorted(rows[0].keys()), sample=rows[0])
            return rows
        if empty:
            return []
        raise RuntimeError(" | ".join(errors))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    t0 = time.time()
    now = datetime.now(timezone.utc)
    client = PolymarketClient()
    conn = db.connect()
    conn.read_only = True
    conn.execute("SET statement_timeout = '180s'")
    conn.commit()

    names = {r["wallet"]: r["name"] for r in conn.execute("SELECT wallet, name FROM sources")}
    latest = conn.execute("SELECT max(day) AS d FROM scores").fetchone()["d"]
    scores = list(conn.execute(
        """SELECT wallet, role, n_settled, n_clv, roi, pnl, lag_clv, lag_clv_se, shrunk_edge, by_sport
           FROM scores WHERE day = %s""", (latest,)))
    conn.commit()
    groups: dict[str, list[dict]] = defaultdict(list)
    for s in scores:
        g = group_of(s)
        if g:
            groups[g].append(s)
    groups["winner"].sort(key=lambda s: -(fnum(s["pnl"]) or 0))
    groups["loser"].sort(key=lambda s: fnum(s["pnl"]) or 0)
    groups["winner"] = groups["winner"][:MAX_WINNERS]
    groups["loser"] = groups["loser"][:MAX_LOSERS]
    wallets = {s["wallet"]: (g, s) for g, ss in groups.items() for s in ss}
    out("diag", what="wallets", day=latest, **{g: len(ss) for g, ss in groups.items()})

    # Dates a game slug may carry for games in the window (slugs use the local game date).
    dates = {(now + timedelta(hours=h)).strftime("%Y-%m-%d") for h in range(-24, int(HOURS_AHEAD) + 24, 6)}

    pos_api = Positions(client)
    held: list[dict] = []
    failed = 0
    stats: dict[str, int] = defaultdict(int)
    for i, (w, (g, s)) in enumerate(wallets.items()):
        try:
            rows = pos_api.get(w)
        except Exception as e:
            failed += 1
            if failed <= 3:
                out("diag", what="positions_failed", wallet=w, error=str(e)[:600])
            if failed >= 10 and not held:
                out("diag", what="giving_up", failed=failed)
                break
            continue
        for p in rows:
            stats["pos_rows"] += 1
            slug = str(pick(p, "event_slug", "eventSlug", "slug", "market_slug") or "")
            if slug:  # no slug in the row: keep it and let Gamma's start time decide
                m = GAME_SLUG.search(slug)
                if not m or slug[m.start() + 1:m.start() + 11] not in dates:
                    continue
            stats["pos_in_window"] += 1
            size = fnum(pick(p, "current_size", "total_size", "size", "shares")) or 0.0
            avg = fnum(pick(p, "avg_price", "avgPrice", "average_price")) or 0.0
            cost = fnum(pick(p, "total_cost_usdc", "entry_cost_usdc", "initial_value", "initialValue"))
            value = cost if cost else size * avg
            if value < MIN_VALUE or size <= 0:
                continue
            held.append({"wallet": w, "group": g, "token": str(pick(p, "token_id", "asset", "tokenId")),
                         "cond": str(pick(p, "condition_id", "conditionId", "condition")),
                         "slug": slug, "title": pick(p, "title", "market_title", "question"),
                         "outcome": pick(p, "outcome"), "size": size, "avg": avg, "value": round(value, 2),
                         "cur": fnum(pick(p, "current_price", "cur_price", "curPrice"))})
        if i % 50 == 0:
            log.info("positions %d/%d wallets, %d held rows", i, len(wallets), len(held))
    out("diag", what="held", rows=len(held), wallets=len({h["wallet"] for h in held}), failed=failed, **stats)

    # Market details from Gamma: start time, prices, outcomes.
    conds = sorted({h["cond"] for h in held if h["cond"] and h["cond"] != "None"})
    markets: dict[str, dict] = {}
    for i in range(0, len(conds), 40):
        try:
            for mk in client.gamma_markets(conds[i:i + 40]):
                markets[mk.get("conditionId")] = mk
        except Exception as e:
            out("diag", what="gamma_markets_failed", error=str(e)[:300])
    lo, hi = now, now + timedelta(hours=HOURS_AHEAD)
    by_cond: dict[str, list[dict]] = defaultdict(list)
    for h in held:
        by_cond[h["cond"]].append(h)
    kept = 0
    for cond, hs in by_cond.items():
        mk = markets.get(cond)
        if not mk or mk.get("closed"):
            continue
        ev = (mk.get("events") or [{}])[0]
        start = parse_ts(mk.get("gameStartTime")) or parse_ts(ev.get("startTime"))
        if not start or not (lo <= start <= hi):
            continue
        tokens = [str(t) for t in parse_json_list(mk.get("clobTokenIds"))]
        outcomes = parse_json_list(mk.get("outcomes"))
        prices = parse_json_list(mk.get("outcomePrices"))
        sides = []
        for ti, tok in enumerate(tokens):
            ps = [h for h in hs if h["token"] == tok]
            money = defaultdict(float)
            count = defaultdict(int)
            for h in ps:
                money[h["group"]] += h["value"]
                count[h["group"]] += 1
            top = sorted(ps, key=lambda h: -h["value"])[:10]
            sides.append({"token": tok, "outcome": outcomes[ti] if ti < len(outcomes) else None,
                          "price": prices[ti] if ti < len(prices) else None,
                          "money": {k: round(v) for k, v in money.items()}, "count": dict(count),
                          "wallets": [{"w": h["wallet"], "name": names.get(h["wallet"]), "group": h["group"],
                                       "value": h["value"], "avg": h["avg"],
                                       "roi": fnum(wallets[h["wallet"]][1]["roi"]),
                                       "pnl": fnum(wallets[h["wallet"]][1]["pnl"]),
                                       "n": wallets[h["wallet"]][1]["n_settled"],
                                       "lag": fnum(wallets[h["wallet"]][1]["lag_clv"]),
                                       "lag_se": fnum(wallets[h["wallet"]][1]["lag_clv_se"])} for h in top]})
        kept += 1
        out("mkt", cond=cond, q=mk.get("question"), event=ev.get("slug"), event_title=ev.get("title"),
            start=start.isoformat(), smt=mk.get("sportsMarketType"), line=mk.get("line"),
            bid=mk.get("bestBid"), ask=mk.get("bestAsk"), vol=mk.get("volumeNum") or mk.get("volume"),
            liq=mk.get("liquidityNum") or mk.get("liquidity"), sides=sides)
    out("diag", what="done", markets=kept, conds=len(conds), seconds=round(time.time() - t0),
        api_calls=client.calls)


log = logging.getLogger("sbmodel.scan")

if __name__ == "__main__":
    main()
