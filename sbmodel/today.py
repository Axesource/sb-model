"""Today's card: what the tracked wallets hold on today's games, with each wallet's own record.

Read-only: nothing is written to the database. Run with `python -m sbmodel.today`.
Games come from today_targets.txt (two keyword groups per line, `;` between the teams, `|` between
spellings) plus every game whose slug starts with a prefix in TODAY_PREFIXES (default: uel).
Output: one JSON object per line, prefixed with "@@ ", for the analysis that turns it into scores.
"""
from __future__ import annotations

import json
import logging
import os
import time
import unicodedata
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from . import db, scoring
from .catalogue import parse_ts
import re

from .client import PolymarketClient, parse_json_list

# A game event slug carries its date; "more markets" companions (totals, BTTS) add a suffix after it.
GAME_SLUG = re.compile(r"-\d{4}-\d{2}-\d{2}(-|$)")

log = logging.getLogger("sbmodel.today")

TARGETS = Path(__file__).resolve().parent.parent / "today_targets.txt"
PREFIXES = [p.strip() for p in os.environ.get("TODAY_PREFIXES", "uel").split(",") if p.strip()]
HOURS_BEFORE = float(os.environ.get("TODAY_HOURS_BEFORE", 2))
HOURS_AHEAD = float(os.environ.get("TODAY_HOURS_AHEAD", 36))
MIN_TRADE = float(os.environ.get("TODAY_MIN_TRADE", 5))
MAX_TRADES = int(os.environ.get("TODAY_MAX_TRADES", 60000))
MIN_POS = float(os.environ.get("TODAY_MIN_POS", 10))
FMT = "%Y-%m-%dT%H:%M:%SZ"


def out(kind: str, **kw) -> None:
    print("@@ " + json.dumps({"kind": kind, **kw}, default=str, separators=(",", ":")), flush=True)


def norm(s: str | None) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def load_targets() -> list[list[list[str]]]:
    if not TARGETS.exists():
        return []
    games = []
    for line in TARGETS.read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            games.append([[norm(a.strip()) for a in side.split("|") if a.strip()] for side in line.split(";")])
    return games


def matches(title: str, game: list[list[str]]) -> bool:
    t = norm(title)
    return all(any(a in t for a in side) for side in game)


def event_start(ev: dict):
    for k in ("startTime", "eventDate"):
        ts = parse_ts(ev.get(k))
        if ts and k == "startTime":
            return ts
    starts = [parse_ts(m.get("gameStartTime")) for m in ev.get("markets") or []]
    starts = [s for s in starts if s]
    return min(starts) if starts else parse_ts(ev.get("eventDate")) or parse_ts(ev.get("endDate"))


def find_events(client: PolymarketClient) -> list[dict]:
    now = datetime.now(timezone.utc)
    lo, hi = now - timedelta(hours=HOURS_BEFORE), now + timedelta(hours=HOURS_AHEAD)
    targets = load_targets()
    found, seen, offset = [], set(), 0
    prefixes = defaultdict(int)
    tags = [t.strip() for t in os.environ.get("TODAY_TAGS", "sports,soccer,nba,basketball,boxing").split(",")]
    pages = [(t, o) for t in tags for o in range(0, 4000, 100)]
    done_tags: set[str] = set()
    rows_by_tag: dict[str, int] = defaultdict(int)
    for tag, offset in pages:
        if tag in done_tags:
            continue
        try:
            page = client.gamma("/events", {"tag_slug": tag, "closed": "false",
                                            "end_date_min": (now - timedelta(hours=12)).strftime(FMT),
                                            "end_date_max": (now + timedelta(days=7)).strftime(FMT),
                                            "limit": 100, "offset": offset}) or []
        except Exception as e:
            out("diag", what="gamma_failed", tag=tag, offset=offset, error=str(e)[:200])
            page = []
        if not page:
            done_tags.add(tag)
            continue
        rows_by_tag[tag] += len(page)
        for ev in page:
            slug = ev.get("slug") or ""
            if ev.get("id") in seen or not GAME_SLUG.search(slug):
                continue
            seen.add(ev.get("id"))
            start = event_start(ev)
            if not start or not (lo <= start <= hi):
                continue
            prefix = slug.split("-", 1)[0]
            prefixes[prefix] += 1
            title = ev.get("title") or ""
            hit = [i for i, g in enumerate(targets) if matches(title, g)]
            if prefix in PREFIXES or hit:
                ev["_start"] = start
                ev["_target"] = hit
                found.append(ev)
    out("diag", what="prefixes_in_window", prefixes=dict(sorted(prefixes.items(), key=lambda x: -x[1])),
        events_scanned=len(seen), selected=len(found), rows_by_tag=dict(rows_by_tag),
        selected_slugs=[e.get("slug") for e in found],
        unmatched_targets=[i for i in range(len(targets)) if not any(i in e["_target"] for e in found)])
    return found


def event_trades(client: PolymarketClient, eid: str) -> tuple[list[dict], str]:
    params = dict(event_id=eid, filter_type="CASH", filter_amount=MIN_TRADE, limit=1000)
    try:
        return list(client.paged("/v2/trades", max_rows=MAX_TRADES, taker_only="false", **params)), "all"
    except httpx.HTTPStatusError as e:
        log.warning("taker_only=false refused for %s (%s); taker trades only", eid, e)
        return list(client.paged("/v2/trades", max_rows=MAX_TRADES, **params)), "taker"


def aggregate(rows: list[dict], gs: int) -> dict[tuple[str, str], dict]:
    agg: dict[tuple[str, str], dict] = {}
    for r in rows:
        w = (r.get("proxy_wallet") or r.get("proxyWallet") or "").lower()
        tok = str(r.get("token_id") or r.get("asset") or "")
        if not w or not tok:
            continue
        ts = int(r.get("timestamp") or 0)
        price, size = float(r.get("price") or 0), float(r.get("size") or 0)
        usdc = float(r.get("usdc_size") or price * size)
        a = agg.setdefault((w, tok), {"buy_usdc": 0.0, "buy_sh": 0.0, "sell_usdc": 0.0, "sell_sh": 0.0,
                                      "live_buy_usdc": 0.0, "live_sell_usdc": 0.0, "first": None, "last": None,
                                      "n": 0, "name": r.get("name") or r.get("pseudonym")})
        buy = str(r.get("side", "")).upper() == "BUY"
        if ts and ts >= gs:
            a["live_buy_usdc" if buy else "live_sell_usdc"] += usdc
            continue
        a["n"] += 1
        if buy:
            a["buy_usdc"] += usdc
            a["buy_sh"] += size
            a["first"] = ts if a["first"] is None else min(a["first"], ts)
            a["last"] = ts if a["last"] is None else max(a["last"], ts)
        else:
            a["sell_usdc"] += usdc
            a["sell_sh"] += size
    return agg


def wallet_records(conn, wallets: list[str]) -> dict[str, dict]:
    """Each wallet's record from its stored picks, scored the same way as the nightly score step."""
    if not wallets:
        return {}
    rows = conn.execute(
        """SELECT s.wallet, t.condition_id, p.avg_price, p.buy_usdc, p.pnl, p.payout, p.settled,
                  p.raw_clv, p.lag_clv, m.sport
           FROM picks p JOIN sources s ON s.id = p.wallet_id JOIN tokens t ON t.id = p.token
           JOIN markets m ON m.condition_id = t.condition_id
           WHERE p.buy_usdc >= 5 AND s.wallet = ANY(%s)""", (wallets,)).fetchall()
    by_w = defaultdict(list)
    for r in rows:
        by_w[r["wallet"]].append(r)
    fills = {r["wallet"]: r for r in conn.execute(
        """SELECT s.wallet, sum(p.n_fills + p.inplay_fills) AS n, sum(p.inplay_fills) AS inplay
           FROM picks p JOIN sources s ON s.id = p.wallet_id WHERE s.wallet = ANY(%s) GROUP BY s.wallet""",
        (wallets,))}
    capped = {r["wallet"]: r["sync_capped"] for r in conn.execute(
        "SELECT wallet, sync_capped FROM sources WHERE wallet = ANY(%s)", (wallets,))}
    res = {}
    for w in wallets:
        ps = by_w.get(w, [])
        if not ps:
            continue
        f = fills.get(w) or {"n": 0, "inplay": 0}
        res[w] = scoring.score_wallet(ps, int(f["n"] or 0), int(f["inplay"] or 0), capped.get(w, False))
    return res


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    t0 = time.time()
    client = PolymarketClient()
    conn = db.connect()
    conn.read_only = True
    conn.execute("SET statement_timeout = '180s'")
    conn.commit()

    sources = {r["wallet"]: r for r in conn.execute(
        "SELECT wallet, id, name, sync_capped, active, discovered_via, last_sync_at FROM sources")}
    latest = conn.execute("SELECT max(day) AS d FROM scores").fetchone()["d"]
    scores = {}
    if latest:
        scores = {r["wallet"]: r for r in conn.execute("SELECT * FROM scores WHERE day = %s", (latest,))}
    roles = defaultdict(int)
    for s in scores.values():
        roles[s["role"]] += 1
    out("diag", what="db", wallets=len(sources), active=sum(1 for s in sources.values() if s["active"]),
        latest_scores_day=latest, scored=len(scores), roles=dict(roles))
    conn.commit()

    events = find_events(client)
    positions: dict[tuple[str, str], dict] = {}
    token_meta: dict[str, dict] = {}
    for ev in events:
        gs = int(ev["_start"].timestamp())
        mk = []
        for m in ev.get("markets") or []:
            toks = [str(t) for t in parse_json_list(m.get("clobTokenIds"))]
            outs = parse_json_list(m.get("outcomes"))
            for i, t in enumerate(toks):
                token_meta[t] = {"event": ev.get("slug"), "cid": m.get("conditionId"), "q": m.get("question"),
                                 "outcome": outs[i] if i < len(outs) else None, "idx": i,
                                 "type": m.get("sportsMarketType"), "line": m.get("line"), "gs": gs}
            mk.append({"cid": m.get("conditionId"), "q": m.get("question"), "title": m.get("groupItemTitle"),
                       "type": m.get("sportsMarketType"), "line": m.get("line"), "outcomes": outs,
                       "prices": parse_json_list(m.get("outcomePrices")), "tokens": toks,
                       "bid": m.get("bestBid"), "ask": m.get("bestAsk"), "last": m.get("lastTradePrice"),
                       "vol": m.get("volumeNum") or m.get("volume"), "liq": m.get("liquidityNum"),
                       "closed": m.get("closed"), "active": m.get("active")})
        out("event", id=ev.get("id"), slug=ev.get("slug"), title=ev.get("title"), start=ev["_start"].isoformat(),
            target=ev["_target"], vol=ev.get("volume"), markets=mk)
        try:
            rows, mode = event_trades(client, str(ev.get("id")))
        except Exception as e:
            out("diag", what="trades_failed", event=ev.get("slug"), error=str(e)[:300])
            continue
        if rows:
            out("diag", what="trade_sample", event=ev.get("slug"), keys=sorted(rows[0].keys()))
        agg = aggregate(rows, gs)
        flow = defaultdict(lambda: {"buy": 0.0, "sell": 0.0, "wallets": 0, "tracked": 0, "top": []})
        for (w, tok), a in agg.items():
            f = flow[tok]
            f["buy"] += a["buy_usdc"]
            f["sell"] += a["sell_usdc"]
            net = a["buy_usdc"] - a["sell_usdc"]
            if a["buy_usdc"] >= MIN_POS:
                f["wallets"] += 1
                f["top"].append((round(net, 2), w, w in sources))
            if w in sources and a["buy_usdc"] >= MIN_POS:
                f["tracked"] += 1
                positions[(w, tok)] = {**a, "src": "trades"}
        for tok, f in flow.items():
            top = sorted(f["top"], reverse=True)[:8]
            out("flow", event=ev.get("slug"), token=tok, outcome=token_meta.get(tok, {}).get("outcome"),
                q=token_meta.get(tok, {}).get("q"), buy=round(f["buy"], 2), sell=round(f["sell"], 2),
                wallets=f["wallets"], tracked=f["tracked"], top=top)
        out("diag", what="trades", event=ev.get("slug"), rows=len(rows), mode=mode, capped=len(rows) >= MAX_TRADES)

    # Positions the nightly sync already stored for these tokens (includes maker fills).
    toks = list(token_meta)
    db_rows = conn.execute(
        """SELECT s.wallet, t.token_id, p.buy_usdc, p.buy_shares, p.sell_usdc, p.sell_shares, p.avg_price,
                  p.first_at, p.last_at, p.n_fills, p.live_buy_usdc, p.live_sell_usdc
           FROM picks p JOIN sources s ON s.id = p.wallet_id JOIN tokens t ON t.id = p.token
           WHERE t.token_id = ANY(%s)""", (toks,)).fetchall() if toks else []
    conn.commit()
    out("diag", what="db_positions", rows=len(db_rows))
    for r in db_rows:
        key = (r["wallet"], r["token_id"])
        d = {"buy_usdc": float(r["buy_usdc"]), "buy_sh": float(r["buy_shares"]), "sell_usdc": float(r["sell_usdc"]),
             "sell_sh": float(r["sell_shares"]), "first": r["first_at"], "last": r["last_at"], "n": r["n_fills"],
             "live_buy_usdc": float(r["live_buy_usdc"]), "live_sell_usdc": float(r["live_sell_usdc"]), "src": "db"}
        if key not in positions or d["buy_usdc"] > positions[key]["buy_usdc"]:
            positions[key] = {**positions.get(key, {}), **d, "src": "db" if key not in positions else "db>trades"}

    wallets = sorted({w for w, _ in positions})
    recs = wallet_records(conn, wallets)
    conn.commit()
    for (w, tok), a in sorted(positions.items(), key=lambda kv: -kv[1]["buy_usdc"]):
        meta = token_meta.get(tok, {})
        out("pos", wallet=w, token=tok, event=meta.get("event"), cid=meta.get("cid"), q=meta.get("q"),
            outcome=meta.get("outcome"), type=meta.get("type"), line=meta.get("line"),
            buy=round(a["buy_usdc"], 2), sell=round(a["sell_usdc"], 2),
            avg=round(a["buy_usdc"] / a["buy_sh"], 4) if a.get("buy_sh") else None,
            net_sh=round(a.get("buy_sh", 0) - a.get("sell_sh", 0), 2), first=a.get("first"), last=a.get("last"),
            live_buy=round(a.get("live_buy_usdc", 0), 2), src=a["src"])
    for w in wallets:
        s = sources.get(w) or {}
        sc = scores.get(w)
        out("wallet", wallet=w, name=s.get("name"), via=s.get("discovered_via"), capped=s.get("sync_capped"),
            last_sync=s.get("last_sync_at"), rec=recs.get(w),
            nightly={k: sc[k] for k in ("day", "role", "n_clv", "n_settled", "roi", "lag_clv", "lag_clv_se",
                                        "shrunk_edge", "flags")} if sc else None)
    out("diag", what="done", seconds=round(time.time() - t0), api_calls=client.calls, wallets=len(wallets),
        positions=len(positions))


if __name__ == "__main__":
    main()
