"""How fast a tail's edge fades: for every pre-game buy by a tail or lighter tail in the last 90 days, the market
price just before the trade, then +2, +5, +10 and +30 minutes, +2 hours, at our next nightly run (10:17 UTC, 5:17 AM
Toronto), at the first run of the full schedule (the nightly and the pre-game runs) and at the pre-game close.
Read-only: nothing is written to the database.

    python -m sbmodel.edgedecay probe        # what the price-history endpoints return (debugging)
    python -m sbmodel.edgedecay probe2       # how long each price grain is kept (debugging)
    python -m sbmodel.edgedecay measure [D]  # the last D days (90); writes out/edge_trades.csv.gz, out/edge_summary.json
    python -m sbmodel.edgedecay oos [D]      # out of sample: tails named from the bets before the last D days (30),
                                             # measured on their trades in those days
"""
from __future__ import annotations

import base64
import bisect
import csv
import gzip
import json
import logging
import math
import statistics
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed

import httpx

from . import config, db
from .client import PolymarketClient

log = logging.getLogger("sbmodel.edgedecay")

OUT = "out"


# ---- probe ---------------------------------------------------------------------------------------------------

def _spacing(pts):
    ts = sorted(int(p["timestamp"]) for p in pts)
    gaps = [b - a for a, b in zip(ts, ts[1:])]
    if not gaps:
        return {}
    gaps.sort()
    return {"n": len(ts), "first": ts[0], "last": ts[-1], "gap_min": gaps[0], "gap_med": gaps[len(gaps) // 2],
            "gap_max": gaps[-1]}


def probe(conn, client: PolymarketClient) -> None:
    spec = client.data("/v2/openapi.json")
    for path in ("/v2/prices-history", "/v2/activity"):
        op = (spec.get("paths", {}).get(path) or {}).get("get") or {}
        print("==", path, (op.get("description") or op.get("summary") or "")[:400])
        for prm in op.get("parameters", []):
            if "$ref" in prm:
                node = spec
                for part in prm["$ref"].lstrip("#/").split("/"):
                    node = node.get(part, {})
                prm = node
            print("  param", json.dumps({k: prm.get(k) for k in ("name", "in", "description")}),
                  json.dumps(prm.get("schema"))[:300])
    rows = conn.execute(
        """WITH tw AS (SELECT src.id FROM scores s JOIN sources src USING (wallet)
                       WHERE s.day = (SELECT max(day) FROM scores) AND s.role IN ('tail', 'light_tail'))
           SELECT t.token_id, extract(epoch FROM m.game_start)::bigint AS gs, p.first_at, p.lag_price, p.close_price
           FROM picks p JOIN tw ON tw.id = p.wallet_id JOIN tokens t ON t.id = p.token
           JOIN markets m ON m.condition_id = t.condition_id
           WHERE m.market_type = 'moneyline' AND m.game_start < now() - interval '2 days' AND p.close_price IS NOT NULL
             AND p.buy_usdc > 50000
           ORDER BY (extract(epoch FROM m.game_start) - p.first_at) DESC LIMIT 2""").fetchall()
    conn.commit()
    for r in rows:
        gs, first = int(r["gs"]), int(r["first_at"])
        print("== token", r["token_id"][:12], "hours before start", round((gs - first) / 3600, 1),
              "db lag", r["lag_price"], "db close", r["close_price"])
        for bucket, start in ((60, first - 3600), (60, gs - 14 * 86400), (300, gs - 14 * 86400), (60, gs - 7200)):
            t0 = time.time()
            body = client.data("/v2/prices-history", token_id=r["token_id"], start=start, end=gs + 1,
                               bucket_seconds=bucket)
            page = body.get("data") or []
            print(f"  data-api bucket={bucket} span_h={round((gs + 1 - start) / 3600, 1)} first page rows={len(page)} "
                  f"keys={sorted(body)} pagination={body.get('pagination')} sample={page[:2]} "
                  f"secs={round(time.time() - t0, 2)}")
            pts = client.price_history(r["token_id"], start, gs + 1, bucket)
            print("   all pages:", _spacing(pts), "last points:", sorted(pts, key=lambda p: int(p["timestamp"]))[-3:])
        for fid in (1, 5):
            try:
                resp = httpx.get("https://clob.polymarket.com/prices-history",
                                 params={"market": r["token_id"], "startTs": first - 3600, "endTs": gs + 1,
                                         "fidelity": fid}, timeout=30)
                h = (resp.json() or {}).get("history") or []
                print(f"  clob fidelity={fid} status={resp.status_code} n={len(h)} first={h[:2]} last={h[-2:]}")
            except Exception as e:  # noqa: BLE001
                print("  clob failed:", e)
    w = conn.execute("""SELECT s.wallet FROM scores s WHERE s.day = (SELECT max(day) FROM scores)
                        AND s.role = 'tail' ORDER BY s.rating DESC LIMIT 1""").fetchone()["wallet"]
    conn.commit()
    body = client.data("/v2/activity", user=w, type="TRADE", limit=3, sort_by="TIMESTAMP", sort_direction="DESC")
    print("== activity newest rows:", json.dumps(body.get("data"), default=str)[:1500])
    print("   now:", int(time.time()))


def probe2(conn, client: PolymarketClient) -> None:
    """Retention of the 60-second grain, what a bucket's timestamp means, and point-in-time reads (as_of)."""
    now = int(time.time())
    rows = conn.execute(
        """WITH tw AS (SELECT src.id FROM scores s JOIN sources src USING (wallet)
                       WHERE s.day = (SELECT max(day) FROM scores) AND s.role IN ('tail', 'light_tail')),
           c AS (SELECT DISTINCT ON (age) t.token_id, extract(epoch FROM m.game_start)::bigint AS gs, p.first_at,
                        p.lag_price, p.close_price,
                        width_bucket(extract(epoch FROM now() - m.game_start) / 86400, 0, 100, 50) AS age
                 FROM picks p JOIN tw ON tw.id = p.wallet_id JOIN tokens t ON t.id = p.token
                 JOIN markets m ON m.condition_id = t.condition_id
                 WHERE m.market_type = 'moneyline' AND m.game_start < now() AND p.close_price IS NOT NULL
                   AND p.buy_usdc > 2000
                 ORDER BY age, p.buy_usdc DESC)
           SELECT * FROM c ORDER BY age""").fetchall()
    conn.commit()
    for r in rows:
        gs, tok = int(r["gs"]), r["token_id"]
        age = round((now - gs) / 86400, 1)
        p60 = client.data("/v2/prices-history", token_id=tok, start=gs - 7200, end=gs + 1, bucket_seconds=60).get("data") or []
        p300 = client.data("/v2/prices-history", token_id=tok, start=gs - 7200, end=gs + 1, bucket_seconds=300).get("data") or []
        a1 = client.data("/v2/prices-history", token_id=tok, as_of=gs - 3601)
        a2 = client.data("/v2/prices-history", token_id=tok, as_of=gs - 1)
        print(f"== age_days={age} n60={len(p60)} n300={len(p300)} db_close={r['close_price']} "
              f"asof(gs-3601)={json.dumps(a1)[:220]} asof(gs-1)={json.dumps(a2)[:220]}")
        if p60 and p300:
            m60 = {int(p["timestamp"]): float(p["price"]) for p in p60}
            same = sum(1 for p in p300 if m60.get(int(p["timestamp"])) == float(p["price"]))
            last_in = sum(1 for p in p300 if m60.get(int(p["timestamp"]) + 240) == float(p["price"]))
            nxt = sum(1 for p in p300 if m60.get(int(p["timestamp"]) + 300) == float(p["price"]))
            prev = sum(1 for p in p300 if m60.get(int(p["timestamp"]) - 60) == float(p["price"]))
            print(f"   300s point equals 60s at same ts: {same}/{len(p300)}, at ts+240: {last_in}, at ts+300: {nxt}, "
                  f"at ts-60: {prev}")
            print("   60s tail:", [(int(p["timestamp"]) - gs, p["price"], p.get("resolution_seconds")) for p in p60[-4:]])
            print("   300s tail:", [(int(p["timestamp"]) - gs, p["price"], p.get("resolution_seconds")) for p in p300[-3:]])
            for k in (-3600, -1800, -600):
                a = client.data("/v2/prices-history", token_id=tok, as_of=gs + k)
                print(f"   as_of gs{k}: {json.dumps(a)[:200]} | 60s point at/before: "
                      f"{max(((t, v) for t, v in m60.items() if t <= gs + k), default=None)}")



# ---- measurement ---------------------------------------------------------------------------------------------

RUN_UTC = 10 * 3600 + 17 * 60   # the nightly's cron: 10:17 UTC, 5:17 AM in Toronto in winter (seconds after midnight)
# Every run that refreshes the card (nightly.yml since Dec 11): the nightly, then pre-game runs at about 11 AM, 4 PM,
# 6:30 PM and 8:30 PM Toronto. Seconds after midnight UTC. The card goes out when a run finishes, a few minutes later
# for a pre-game run and hours later for the nightly, so the prices "at the run" flatter the card.
SCHED_UTC = (RUN_UTC, 16 * 3600 + 7 * 60, 21 * 3600 + 7 * 60, 23 * 3600 + 37 * 60, 1 * 3600 + 37 * 60)
CARD_HOURS = 36            # the card lists games starting in the next 36 hours
FINE_DAYS = 6.8            # Polymarket keeps 1-minute prices about 7 days,
COARSE_DAYS = 60.0         # 5-minute prices about 61 days, and 30-minute prices before that
GOOD_GAP = 300             # a step counts only if its price was sampled within 5 minutes of when it should be
STEPS = (("p2m", 120), ("p5m", 300), ("p10m", 600), ("p30m", 1800), ("p2h", 7200))
HOUR_BINS = ((0, 1, "<1h"), (1, 3, "1-3h"), (3, 12, "3-12h"), (12, 36, "12-36h"), (36, 1e9, ">36h"))


def next_run(ts: int) -> int:
    """The first nightly run (10:17 UTC) strictly after ts."""
    day = ts - ts % 86400
    run = day + RUN_UTC
    return run if run > ts else run + 86400


def bet_run(ts: int, gs: int) -> int | None:
    """The first run after ts whose card can hold the game (it starts within CARD_HOURS); None if none before gs."""
    run = next_run(ts)
    while gs - run > CARD_HOURS * 3600:
        run += 86400
    return run if run < gs else None


def sched_run(ts: int, gs: int) -> int | None:
    """bet_run for the full schedule: the first nightly or pre-game run after ts whose card can hold the game."""
    lo = max(ts + 1, gs - CARD_HOURS * 3600)
    day = lo - lo % 86400
    for run in sorted(day + k * 86400 + d for k in (0, 1) for d in SCHED_UTC):
        if run >= lo:
            return run if run < gs else None
    return None


def load_picks(conn, since: int, wallets: dict[str, dict] | None = None) -> list[dict]:
    """Picks on sides and totals of started games, first bought since `since`, by today's tails and lighter tails
    (or by the wallets given: wallet -> {role, rating, median_stake})."""
    if wallets is not None:
        return _load_picks_for(conn, since, wallets)
    rows = conn.execute(
        """WITH tw AS (SELECT src.id, src.wallet, coalesce(nullif(src.name, ''), left(src.wallet, 10)) AS name,
                              s.role, s.rating::float8 AS rating, s.median_stake::float8 AS median_stake
                       FROM scores s JOIN sources src USING (wallet)
                       WHERE s.day = (SELECT max(day) FROM scores) AND s.role IN ('tail', 'light_tail'))
           SELECT tw.wallet, tw.name, tw.role, tw.rating, tw.median_stake, t.token_id, t.outcome, m.condition_id,
                  m.sport, m.market_type, m.event_title, extract(epoch FROM m.game_start)::bigint AS gs, p.first_at,
                  p.buy_usdc, p.buy_shares, p.sell_shares, p.avg_price, p.lag_price, p.close_price
           FROM tw JOIN picks p ON p.wallet_id = tw.id JOIN tokens t ON t.id = p.token
           JOIN markets m ON m.condition_id = t.condition_id
           WHERE m.market_type = ANY(%s) AND m.game_start < now() AND p.first_at >= %s AND p.buy_usdc >= %s""",
        (list(config.MAIN_LINES), since, config.MIN_PICK_USDC)).fetchall()
    conn.commit()
    from .scoring import classify
    out = []
    for r in rows:
        r = dict(r)
        r["gs"] = int(r["gs"])
        r["status"] = classify(r) or "counted"
        out.append(r)
    return out


def _load_picks_for(conn, since: int, wallets: dict[str, dict]) -> list[dict]:
    rows = conn.execute(
        """SELECT src.wallet, coalesce(nullif(src.name, ''), left(src.wallet, 10)) AS name, t.token_id, t.outcome,
                  m.condition_id, m.sport, m.market_type, m.event_title, extract(epoch FROM m.game_start)::bigint AS gs,
                  p.first_at, p.buy_usdc, p.buy_shares, p.sell_shares, p.avg_price, p.lag_price, p.close_price
           FROM sources src JOIN picks p ON p.wallet_id = src.id JOIN tokens t ON t.id = p.token
           JOIN markets m ON m.condition_id = t.condition_id
           WHERE src.wallet = ANY(%s) AND m.market_type = ANY(%s) AND m.game_start < now() AND p.first_at >= %s
             AND p.buy_usdc >= %s""",
        (list(wallets), list(config.MAIN_LINES), since, config.MIN_PICK_USDC)).fetchall()
    conn.commit()
    from .scoring import classify
    out = []
    for r in rows:
        r = dict(r)
        r.update(wallets[r["wallet"]])
        r["gs"] = int(r["gs"])
        r["status"] = classify(r) or "counted"
        out.append(r)
    return out


def oos_tails(conn, cutoff: int, days: int = 90) -> dict[str, dict]:
    """Tails as the scoring would have named them at `cutoff`, from the bets on games that started in the `days`
    before it (no lifetime record: the all-time board includes what came after). An out-of-sample check: their
    trades after the cutoff were not used to pick them."""
    from .scoring import score_wallet
    picks = conn.execute(
        """SELECT s.wallet, t.condition_id, p.avg_price, p.buy_usdc, p.buy_shares, p.sell_shares, p.pnl, p.payout,
                  p.settled, p.raw_clv, p.lag_price, p.lag_clv, m.sport, m.market_type
           FROM picks p JOIN sources s ON s.id = p.wallet_id JOIN tokens t ON t.id = p.token
           JOIN markets m ON m.condition_id = t.condition_id
           WHERE p.buy_usdc >= %s AND m.game_start < to_timestamp(%s) AND m.game_start >= to_timestamp(%s)""",
        (config.MIN_PICK_USDC, cutoff, cutoff - days * 86400)).fetchall()
    fills = {r["wallet"]: r for r in conn.execute(
        """SELECT s.wallet, sum(p.n_fills + p.inplay_fills) AS n, sum(p.inplay_fills) AS inplay
           FROM picks p JOIN sources s ON s.id = p.wallet_id GROUP BY s.wallet""")}
    src = {r["wallet"]: r for r in conn.execute("SELECT wallet, sync_capped, heavy FROM sources")}
    conn.commit()
    by_wallet: dict[str, list] = defaultdict(list)
    for p in picks:
        by_wallet[p["wallet"]].append(p)
    out = {}
    for w, ps in by_wallet.items():
        f = fills.get(w) or {"n": 0, "inplay": 0}
        info = src.get(w) or {"sync_capped": False, "heavy": False}
        s = score_wallet(ps, f["n"], f["inplay"], info["sync_capped"], info["heavy"], None)
        if s["role"] == "tail":
            out[w] = {"role": "tail", "rating": s["rating"], "median_stake": s["median_stake"]}
    log.info("out-of-sample tails as of %s: %d (from %d wallets' bets)",
             time.strftime("%Y-%m-%d", time.gmtime(cutoff)), len(out), len(by_wallet))
    return out


def wallet_trades(client: PolymarketClient, wallet: str, picks: dict[str, dict], since: int) -> list[dict]:
    """The wallet's pre-game buys on these picks' tokens, fills at the same second merged into one trade."""
    conds = sorted({p["condition_id"] for p in picks.values()})
    agg: dict[tuple, list] = {}
    for i in range(0, len(conds), 20):
        for r in client.activity_in(wallet, conds[i:i + 20], since):
            if (r.get("side") or "").upper() != "BUY":
                continue
            p = picks.get(str(r.get("token_id")))
            ts = int(r.get("timestamp") or 0)
            if p is None or ts >= p["gs"] or ts < since:
                continue
            size = float(r.get("size") or 0)
            usdc = float(r.get("usdc_size") or float(r.get("price") or 0) * size)
            a = agg.setdefault((p["token_id"], ts), [0.0, 0.0])
            a[0] += size
            a[1] += usdc
    return [{"token_id": tok, "ts": ts, "shares": a[0], "usdc": a[1], "fill": a[1] / a[0] if a[0] else None}
            for (tok, ts), a in agg.items() if a[0] > 0]


def token_series(client: PolymarketClient, token_id: str, first: int, gs: int, now: int) -> list[tuple]:
    """(ts, price, resolution) samples before the game starts, finest available for each stretch of time.
    Each sample is the last price at or before its timestamp."""
    pts: dict[int, tuple] = {}
    want = first - 900
    fine0, coarse0 = int(now - FINE_DAYS * 86400), int(now - COARSE_DAYS * 86400)
    asks = []
    if want < coarse0:
        asks.append((want, min(gs + 1, coarse0 + 3600), 1800))
    if gs > coarse0:
        asks.append((max(want, coarse0), gs + 1, 300))
    if gs > fine0:
        asks.append((max(want, fine0), gs + 1, 60))
    # The endpoint takes at most 15 days a request: longer stretches go in pieces.
    span = 15 * 86400 - 60
    asks = [(a, min(a + span, end), bucket) for start, end, bucket in asks for a in range(start, end, span)]
    for start, end, bucket in asks:
        if end <= start:
            continue
        for p in client.price_history(token_id, start, end, bucket):
            ts, res = int(p["timestamp"]), int(p.get("resolution_seconds") or 0)
            if ts >= gs or res == 0 or p.get("price") is None:
                continue  # the tip (now's price, stamped at the window's end) and anything in play
            if ts not in pts or res < pts[ts][2]:
                pts[ts] = (ts, float(p["price"]), res)
    return [pts[k] for k in sorted(pts)]


def _before(ts_list, series, x):
    i = bisect.bisect_right(ts_list, x) - 1
    return series[i] if i >= 0 else None


def _after(ts_list, series, x):
    i = bisect.bisect_left(ts_list, x)
    return series[i] if i < len(series) else None


def trade_row(tr: dict, p: dict, ts_list, series) -> dict:
    t, gs = tr["ts"], p["gs"]
    close = _before(ts_list, series, gs - 1)
    base = _before(ts_list, series, t - 1)
    row = {"wallet": p["wallet"], "name": p["name"], "role": p["role"], "rating": p["rating"], "sport": p["sport"],
           "market_type": p["market_type"], "event": p["event_title"], "outcome": p["outcome"],
           "condition_id": p["condition_id"], "token_id": p["token_id"], "status": p["status"],
           "game_start": gs, "trade_ts": t, "hours_before": round((gs - t) / 3600, 3),
           "shares": round(tr["shares"], 4), "usdc": round(tr["usdc"], 2),
           "fill": round(tr["fill"], 4) if tr["fill"] is not None else None,
           "pick_usdc": round(float(p["buy_usdc"]), 2), "median_stake": p["median_stake"],
           "first_entry": int(t == p["first_trade"]),
           "base": base[1] if base else None, "base_gap": t - base[0] if base else None,
           "base_res": base[2] if base else None,
           "close": close[1] if close else None, "close_gap": gs - close[0] if close else None}
    worst = 0
    for name, dt in STEPS:
        if t + dt >= gs:
            row[name], gap = row["close"], row["close_gap"]
        else:
            s = _after(ts_list, series, t + dt)
            row[name], gap = (s[1], s[0] - t - dt) if s else (row["close"], row["close_gap"])
        if gap is not None:
            worst = max(worst, gap)
    run = next_run(t)
    row["run_ts"] = run
    row["missed"] = int(run >= gs)
    s = _after(ts_list, series, run) if run < gs else None
    row["p_run"] = s[1] if s else None
    br = bet_run(t, gs)
    row["bet_run_ts"] = br
    s = _after(ts_list, series, br) if br else None
    row["p_bet_run"] = s[1] if s else None
    sr = sched_run(t, gs)
    row["sched_ts"] = sr
    s = _after(ts_list, series, sr) if sr else None
    row["p_sched"] = s[1] if s else None
    row["step_gap"] = worst
    row["good"] = int(base is not None and close is not None and row["base_gap"] <= GOOD_GAP
                      and row["close_gap"] <= GOOD_GAP and worst <= GOOD_GAP)
    row["minute"] = int(row["good"] and row["base_res"] == 60 and row["base_gap"] <= 60 and worst <= 60)
    return row


def measure(conn, client: PolymarketClient, days: int = 90, wallets: dict[str, dict] | None = None) -> list[dict]:
    now = int(time.time())
    since = now - days * 86400
    picks = load_picks(conn, since, wallets)
    log.info("picks: %d on %d tokens by %d wallets", len(picks), len({p["token_id"] for p in picks}),
             len({p["wallet"] for p in picks}))
    by_wallet: dict[str, dict[str, dict]] = defaultdict(dict)
    for p in picks:
        by_wallet[p["wallet"]][p["token_id"]] = p
    trades: list[tuple[dict, dict]] = []
    with ThreadPoolExecutor(max_workers=config.WORKERS) as pool:
        futs = {pool.submit(wallet_trades, client, w, ps, since): w for w, ps in by_wallet.items()}
        for f in as_completed(futs):
            w = futs[f]
            try:
                got = f.result()
            except Exception as e:  # noqa: BLE001
                log.warning("trades %s failed: %s", w, e)
                continue
            for tr in got:
                trades.append((tr, by_wallet[w][tr["token_id"]]))
            log.info("trades %s: %d", w, len(got))
    for tr, p in trades:
        p["first_trade"] = min(p.get("first_trade") or tr["ts"], tr["ts"])
    by_token: dict[str, list] = defaultdict(list)
    for tr, p in trades:
        by_token[tr["token_id"]].append((tr, p))
    log.info("trades: %d on %d tokens", len(trades), len(by_token))

    def one(tok):
        items = by_token[tok]
        gs = items[0][1]["gs"]
        series = token_series(client, tok, min(tr["ts"] for tr, _ in items), gs, now)
        ts_list = [s[0] for s in series]
        return [trade_row(tr, p, ts_list, series) for tr, p in items]

    rows: list[dict] = []
    done = 0
    with ThreadPoolExecutor(max_workers=config.WORKERS) as pool:
        futs = [pool.submit(one, tok) for tok in by_token]
        for f in as_completed(futs):
            try:
                rows += f.result()
            except Exception as e:  # noqa: BLE001
                log.warning("prices failed: %s", e)
            done += 1
            if done % 2000 == 0:
                log.info("priced %d/%d tokens", done, len(by_token))
    return rows


# ---- summary -------------------------------------------------------------------------------------------------

def _stats(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return None
    n = len(xs)
    m = sum(xs) / n
    se = statistics.stdev(xs) / math.sqrt(n) if n > 1 else None
    return {"n": n, "mean": round(m, 3), "se": round(se, 3) if se is not None else None,
            "median": round(statistics.median(xs), 3)}


def _wmean(xs, ws):
    pairs = [(x, w) for x, w in zip(xs, ws) if x is not None and w]
    tw = sum(w for _, w in pairs)
    return round(sum(x * w for x, w in pairs) / tw, 3) if tw else None


def step_table(rows: list[dict], weight: str | None = None) -> dict:
    """Average move toward the tail's side (cents) from the price just before the trade, at each step."""
    out = {"n": len(rows)}
    if not rows:
        return out
    cols = [name for name, _ in STEPS] + ["close"]
    ws = [r[weight] for r in rows] if weight else None
    for c in cols:
        xs = [100 * (r[c] - r["base"]) for r in rows]
        out[c] = _stats(xs) if not ws else {"mean": _wmean(xs, ws)}
    # Our 5 AM run: only trades it can still bet before the game starts; and all trades, counting a missed one as
    # if the whole move had happened before the run.
    caught = [r for r in rows if not r["missed"] and r["p_run"] is not None]
    xs = [100 * (r["p_run"] - r["base"]) for r in caught]
    out["run_caught"] = _stats(xs) if not ws else {"mean": _wmean(xs, [r[weight] for r in caught])}
    xs = [100 * ((r["close"] if r["missed"] or r["p_run"] is None else r["p_run"]) - r["base"]) for r in rows]
    out["run_all"] = _stats(xs) if not ws else {"mean": _wmean(xs, ws)}
    out["caught_share"] = round(len(caught) / len(rows), 3)
    # The same for the full schedule (the nightly and the pre-game runs).
    caught = [r for r in rows if r["p_sched"] is not None]
    xs = [100 * (r["p_sched"] - r["base"]) for r in caught]
    out["sched_caught"] = _stats(xs) if not ws else {"mean": _wmean(xs, [r[weight] for r in caught])}
    xs = [100 * ((r["p_sched"] if r["p_sched"] is not None else r["close"]) - r["base"]) for r in rows]
    out["sched_all"] = _stats(xs) if not ws else {"mean": _wmean(xs, ws)}
    out["sched_caught_share"] = round(len(caught) / len(rows), 3)
    total = out["close"]["mean"]
    if total:
        out["share_of_close_move"] = {c: round(out[c]["mean"] / total, 3) for c in cols + ["run_all", "sched_all"]
                                      if out.get(c) and out[c].get("mean") is not None}
    return out


def clv_compare(rows: list[dict]) -> dict:
    """CLV per signal (close minus our entry, cents and % of the price paid) for a trigger that bets a few minutes
    after the tail, against the nightly card, which bets at the first run that lists the game (none if the game
    starts first)."""
    out = {"signals": len(rows)}
    if not rows:
        return out
    days = max(1.0, (max(r["trade_ts"] for r in rows) - min(r["trade_ts"] for r in rows)) / 86400)
    out["signals_per_day"] = round(len(rows) / days, 1)
    for name in ("p2m", "p5m", "p10m"):
        out[f"trigger_{name}"] = {
            "clv_cents": _stats([100 * (r["close"] - r[name]) for r in rows]),
            "clv_pct": _stats([100 * (r["close"] - r[name]) / r[name] for r in rows if r[name]])}
    bet = [r for r in rows if r["p_bet_run"] is not None]
    out["nightly_bets"] = len(bet)
    out["nightly_share"] = round(len(bet) / len(rows), 3)
    out["nightly_on_its_bets"] = {
        "clv_cents": _stats([100 * (r["close"] - r["p_bet_run"]) for r in bet]),
        "clv_pct": _stats([100 * (r["close"] - r["p_bet_run"]) / r["p_bet_run"] for r in bet if r["p_bet_run"]])}
    out["trigger_p5m_on_same_bets"] = {"clv_cents": _stats([100 * (r["close"] - r["p5m"]) for r in bet])}
    out["nightly_per_signal"] = {"clv_cents": _stats([100 * (r["close"] - r["p_bet_run"]) if r["p_bet_run"] is not None
                                                      else 0.0 for r in rows])}
    out["added_per_signal_p5m"] = {"clv_cents": _stats([
        100 * ((r["close"] - r["p5m"]) - ((r["close"] - r["p_bet_run"]) if r["p_bet_run"] is not None else 0.0))
        for r in rows])}
    # Against the full schedule (the nightly and the pre-game runs), with the trigger in within 2 minutes.
    bet = [r for r in rows if r["p_sched"] is not None]
    out["sched_bets"] = len(bet)
    out["sched_share"] = round(len(bet) / len(rows), 3)
    out["sched_on_its_bets"] = {
        "clv_cents": _stats([100 * (r["close"] - r["p_sched"]) for r in bet]),
        "clv_pct": _stats([100 * (r["close"] - r["p_sched"]) / r["p_sched"] for r in bet if r["p_sched"]])}
    out["trigger_p2m_on_sched_bets"] = {"clv_cents": _stats([100 * (r["close"] - r["p2m"]) for r in bet])}
    out["sched_per_signal"] = {"clv_cents": _stats([100 * (r["close"] - r["p_sched"]) if r["p_sched"] is not None
                                                    else 0.0 for r in rows])}
    for name in ("p2m", "p5m"):
        out[f"added_vs_sched_{name}"] = {"clv_cents": _stats([
            100 * ((r["close"] - r[name]) - ((r["close"] - r["p_sched"]) if r["p_sched"] is not None else 0.0))
            for r in rows])}
    return out


def summarize(rows: list[dict]) -> dict:
    good = [r for r in rows if r["good"] and r["base"] is not None]
    counted = [r for r in good if r["status"] == "counted"]
    first = [r for r in counted if r["first_entry"]]
    out = {"trades_found": len(rows), "trades_with_5min_prices": len(good), "trades_counted_picks": len(counted),
           "first_entries": len(first),
           "minute_first_entries": sum(1 for r in first if r["minute"]),
           "pick_status": dict(Counter(r["status"] for r in good if r["first_entry"])),
           "window": [time.strftime("%Y-%m-%d", time.gmtime(min(r["trade_ts"] for r in good))) if good else None,
                      time.strftime("%Y-%m-%d", time.gmtime(max(r["trade_ts"] for r in good))) if good else None]}
    out["first_entry"] = step_table(first)
    out["first_entry_minute_data"] = step_table([r for r in first if r["minute"]])
    out["every_trade"] = step_table(counted)
    out["every_trade_by_stake"] = step_table(counted, weight="usdc")
    out["first_entry_by_role"] = {k: step_table([r for r in first if r["role"] == k]) for k in ("tail", "light_tail")}
    out["first_entry_by_hours_before"] = {
        label: step_table([r for r in first if lo <= r["hours_before"] < hi]) for lo, hi, label in HOUR_BINS}
    sports = Counter(r["sport"] for r in first).most_common(8)
    out["first_entry_by_sport"] = {s: step_table([r for r in first if r["sport"] == s]) for s, _ in sports}
    out["first_entry_by_wallet"] = {w: step_table([r for r in first if r["name"] == w])
                                    for w, _ in Counter(r["name"] for r in first).most_common()}
    out["clv_first_entry"] = clv_compare(first)
    out["clv_first_entry_minute_data"] = clv_compare([r for r in first if r["minute"]])
    out["clv_first_entry_incl_flipped"] = clv_compare(
        [r for r in good if r["first_entry"] and r["status"] in ("counted", "flipped")])
    out["clv_first_entry_by_role"] = {k: clv_compare([r for r in first if r["role"] == k]) for k in ("tail", "light_tail")}
    big = [r for r in first if r["median_stake"] and r["pick_usdc"] >= r["median_stake"]]
    out["clv_first_entry_stake_at_least_median"] = clv_compare(big)
    out["clv_first_entry_by_hours_before"] = {
        label: clv_compare([r for r in first if lo <= r["hours_before"] < hi]) for lo, hi, label in HOUR_BINS}
    return out


CSV_COLS = ["wallet", "name", "role", "rating", "sport", "market_type", "event", "outcome", "condition_id",
            "token_id", "status", "game_start", "trade_ts", "hours_before", "shares", "usdc", "fill", "pick_usdc",
            "median_stake", "first_entry", "base", "base_gap", "base_res", "p2m", "p5m", "p10m", "p30m", "p2h",
            "run_ts", "missed", "p_run", "bet_run_ts", "p_bet_run", "sched_ts", "p_sched", "close", "close_gap",
            "step_gap", "good", "minute"]


def write_csv(rows: list[dict], path: str) -> None:
    iso = lambda ts: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts)) if ts else ""  # noqa: E731
    with gzip.open(path, "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(CSV_COLS)
        for r in sorted(rows, key=lambda r: (r["trade_ts"], r["wallet"])):
            w.writerow([iso(r[c]) if c in ("game_start", "trade_ts", "run_ts", "bet_run_ts", "sched_ts") else
                        "" if r[c] is None else round(r[c], 4) if isinstance(r[c], float) else r[c]
                        for c in CSV_COLS])


def dump(path: str, tag: str) -> None:
    """Print a file into the log as base64 lines (the run's artifacts can't be downloaded from where we read)."""
    data = base64.b64encode(open(path, "rb").read()).decode()
    for i in range(0, len(data), 60000):
        print(f"{tag}|{i // 60000}|{data[i:i + 60000]}")
    print(f"{tag}|END|{len(data)}")


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    conn = db.connect()
    client = PolymarketClient()
    mode = argv[0] if argv else "measure"
    import os
    os.makedirs(OUT, exist_ok=True)
    if mode == "probe":
        probe(conn, client)
    if mode == "probe2":
        probe2(conn, client)
    if mode in ("measure", "oos"):
        days = int(argv[1]) if len(argv) > 1 else (90 if mode == "measure" else 30)
        # oos: tails named from the bets before the last `days` days, measured on their trades in those days.
        wallets = oos_tails(conn, int(time.time()) - days * 86400) if mode == "oos" else None
        rows = measure(conn, client, days, wallets)
        write_csv(rows, f"{OUT}/edge_trades.csv.gz")
        summary = summarize(rows)
        with open(f"{OUT}/edge_summary.json", "w") as f:
            json.dump(summary, f, indent=1, default=str)
        print("SUMMARY " + json.dumps(summary, default=str))
        dump(f"{OUT}/edge_trades.csv.gz", "CSVGZ")
        with open(f"{OUT}/probe.txt", "w") as f:
            f.write("artifact test\n")
    log.info("API calls: %d", client.calls)


if __name__ == "__main__":
    main()
