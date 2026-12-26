"""Can a live scan read what the tape read? Two read-only checks against Polymarket's public APIs, no database.

A. The trades feed against the tape: every pre-game trade of the settled markets in research/calls/parity_ids.csv, read
   from /v2/trades once with the taker rows only and once with the makers' too -> OUT/parity_trades.csv.gz.
B. What one scan needs for the next 48 hours, and how long it takes: the markets (Gamma), their trades (Data API) and their
   order books (CLOB) -> OUT/live_markets.csv.gz, live_trades.csv.gz, live_books.csv.gz.
"""
from __future__ import annotations

import csv
import gzip
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sbmodel import catalogue as C
from sbmodel.client import GAME_SLUG

from .common import CLOB_API, DATA_API, GAMMA_API, OUT, Http, emit

TYPES = ("moneyline", "spreads", "totals", "child_moneyline", "map_handicap")


def write(name, cols, rows):
    OUT.mkdir(parents=True, exist_ok=True)
    with gzip.open(OUT / f"{name}.csv.gz", "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        w.writerows(rows)


def trades(http, conds, taker_only, until=None, max_pages=400):
    """Every trade of these markets, newest first (until: cond -> keep only trades before this time)."""
    out, cursor, pages, bust = [], None, 0, int(time.time())
    while pages < max_pages:
        q = {"condition": ",".join(conds), "taker_only": str(taker_only).lower(), "limit": 1000, "_": bust}
        if cursor:
            q["cursor"] = cursor
        body = http.get(DATA_API + "/v2/trades", q)
        rows = body.get("data") or [] if isinstance(body, dict) else []
        pages += 1
        for x in rows:
            c = x.get("condition_id")
            if until is None or int(x["timestamp"]) < until[c]:
                out.append((c, x["timestamp"], x.get("proxy_wallet"), x.get("side"), x.get("size"), x.get("price"),
                            x.get("outcome_index"), (x.get("transaction_hash") or "")[2:14], int(taker_only)))
        pag = (body.get("pagination") or {}) if isinstance(body, dict) else {}
        cursor = pag.get("next_cursor")
        if not cursor or not rows:
            break
    return out, pages


COLS = ["cond", "ts", "wallet", "side", "size", "price", "idx", "tx", "taker_only"]


def parity(http):
    ids = [(c, int(g)) for c, g in csv.reader(open(Path(__file__).parent / "calls" / "parity_ids.csv"))]
    t0, until = time.time(), dict(ids)
    jobs = [([c], k) for c, _ in ids for k in (True, False)]
    with ThreadPoolExecutor(8) as pool:
        got = list(pool.map(lambda j: trades(http, j[0], j[1], until), jobs))
    rows = [r for g, _ in got for r in g]
    write("parity_trades", COLS, rows)
    emit("PARITY", {"markets": len(ids), "rows": len(rows), "pages": sum(p for _, p in got), "seconds": round(time.time() - t0, 1)})


def markets(http):
    now = datetime.now(timezone.utc)
    rows, pages = [], 0
    codes = {s["sport"].lower() for s in http.get(f"{GAMMA_API}/sports") if s.get("sport")}

    def one(kind):
        out, cursor, n = [], None, 0
        while True:
            q = {"closed": "false", "sports_market_types": kind, "volume_num_min": 100, "limit": 100,
                 "end_date_min": (now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "end_date_max": (now + timedelta(days=12)).strftime("%Y-%m-%dT%H:%M:%SZ")}
            if cursor:
                q["after_cursor"] = cursor
            body = http.get(f"{GAMMA_API}/markets/keyset", q)
            n += 1
            got = body.get("markets") or body.get("data") or [] if isinstance(body, dict) else body
            out += got
            cursor = body.get("next_cursor") if isinstance(body, dict) else None
            if not cursor or not got:
                if n == 1 and not got:
                    emit("MARKETS_BODY", {"kind": kind, "body": str(body)[:500]})
                return out, n
    t0 = time.time()
    with ThreadPoolExecutor(5) as pool:
        for got, n in pool.map(one, TYPES):
            rows += got
            pages += n
    emit("MARKETS", {"markets": len(rows), "pages": pages, "seconds": round(time.time() - t0, 1)})
    out = []
    for m in rows:
        r = C.parse_market(m, codes)
        ev = (m.get("events") or [{}])[0]
        if not r["game_start"] or not r["token_ids"]:
            continue
        out.append([r["condition_id"], ev.get("id"), r["event_slug"], m.get("slug"), r["question"], m.get("groupItemTitle"), r["sport"],
                    r["market_type"], r["line"], int(r["game_start"].timestamp()), m.get("endDate"), m.get("volumeNum"), m.get("bestBid"),
                    m.get("bestAsk"), "|".join(map(str, r["outcomes"])), "|".join(r["token_ids"]), m.get("id"), m.get("groupItemThreshold"),
                    int(bool(GAME_SLUG.search(ev.get("slug") or ""))), m.get("feesEnabled"), (m.get("feeSchedule") or {}).get("rate")])
    write("live_markets", ["cond", "event_id", "ev", "slug", "question", "git", "sport", "mt", "line", "gs", "end", "volume", "bid", "ask",
                           "outcomes", "tokens", "id", "thr", "game_slug", "fees", "fee_rate"], out)
    return out


def live(http):
    ms = markets(http)
    now = time.time()
    ms = [m for m in ms if now - 3600 < m[9] < now + 48 * 3600 and m[18] and not (m[6] or "").startswith("setka")]
    conds = sorted(m[0] for m in ms)
    t0 = time.time()
    jobs = [(conds[i:i + 20], k) for i in range(0, len(conds), 20) for k in (True, False)]
    with ThreadPoolExecutor(8) as pool:
        got = list(pool.map(lambda j: trades(http, *j), jobs))
    rows = [r for g, _ in got for r in g]
    write("live_trades", COLS, rows)
    emit("LIVE_TRADES", {"markets": len(conds), "rows": len(rows), "pages": sum(p for _, p in got), "most_pages": max(p for _, p in got),
                         "seconds": round(time.time() - t0, 1), "newest_age_s": round(t0 - max(int(r[1]) for r in rows)) if rows else None})
    t0, toks = time.time(), [t for m in ms for t in m[15].split("|")]
    books = []

    def book(chunk):
        r = http.c.post(f"{CLOB_API}/books", json=[{"token_id": t} for t in chunk])
        r.raise_for_status()
        return r.json()
    with ThreadPoolExecutor(4) as pool:
        for res in pool.map(book, [toks[i:i + 200] for i in range(0, len(toks), 200)]):
            for b in res:
                bid = sorted(((float(x["price"]), float(x["size"])) for x in b.get("bids") or []), reverse=True)[:2]
                ask = sorted((float(x["price"]), float(x["size"])) for x in b.get("asks") or [])[:2]
                books.append([b.get("asset_id"), b.get("timestamp"), *(bid[0] if bid else (None, None)), *(ask[0] if ask else (None, None)),
                              b.get("tick_size")])
    write("live_books", ["token", "ts", "bid", "bid_size", "ask", "ask_size", "tick"], books)
    emit("LIVE_BOOKS", {"tokens": len(toks), "books": len(books), "seconds": round(time.time() - t0, 1), "at": int(time.time())})


def main():
    http = Http(18)
    live(http)
    parity(http)
    emit("CALLS", http.calls)


if __name__ == "__main__":
    main()
