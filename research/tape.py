"""The sports tape: every fill on a Polymarket sports game since the V2 exchanges went live, read from the chain.

The tracker sees a wallet only once it is found (the sports leaderboards and the biggest games) and reads at most
90 days of it. Here every pre-game sports bet by every wallet is kept, from the order-fill events the exchanges emit
on Polygon, so wallets can be scored without being found first and the backtest can include wallets cleanup removed.

Two steps, run by `python -m research.tape` (GitHub Actions; resumable, so repeated runs carry on):

1. **catalogue**: every sports game market from Gamma (`/events?tag_slug=sports`, by end-date windows, closed and
   open) since 20 Apr 2026, kept to the scored kinds (`MAIN_LINES`, as `sbmodel.catalogue` decides it). Each outcome
   token gets a small stable number (`tid`); a later run adds new tokens and keeps the old numbers.
2. **chain**: the `OrderFilled` events of both V2 exchanges (CTF Exchange and Neg Risk CTF Exchange, live 28 Apr
   2026) through Envio HyperSync (`HYPERSYNC_API`, a free token), keeping fills of catalogue tokens. One event per
   order filled: the order's owner (`wallet`), whether it was the taker order (`role` t, its `taker` is the exchange)
   or a resting one (m), BUY or SELL, and the USDC and shares that order exchanged. Every wallet's fills are
   therefore counted once each, from its own side.

Files go to the repository's `tape` release, never to the database: `catalogue.csv.gz`, `fills-<from>-<to>.csv.gz`
(one per span of blocks), `unknown-<from>.csv.gz` (per run: tokens seen that aren't in the catalogue, with counts,
to find gaps) and `state.json` (the next block to read). `research/tape_board.py` scores wallets from them.

Before 28 Apr 2026 Polymarket ran the V1 exchanges, whose events are laid out differently; they aren't read. The
Protocol V2 exchange (0xe3333…), where new markets have traded since 2 Nov, was added on Dec 25: research/tape_positions.py
read it up to block POSITIONS_READ_TO, into `pfills-*` files, and from there on this reader has all three. The catalogue
leaves out Polymarket's "- More Markets" events (their slugs don't end in a date), which hold soccer's totals and spreads.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import csv
import gzip
import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sbmodel import catalogue as C
from sbmodel.client import GAME_SLUG

from .common import GAMMA_API, Http, emit

EXCHANGES = {
    "c": "0xe111180000d2663c0091e4f400237545b87b996b",   # CTF Exchange V2
    "n": "0xe2222d279d744050d28e00520010520000310f59",   # Neg Risk CTF Exchange V2
    "p": "0xe3333700ca9d93003f00f0f71f8515005f6c00aa",   # Protocol V2, where new markets have traded since Nov 2
}
BY_ADDRESS = {v: k for k, v in EXCHANGES.items()}
# keccak("OrderFilled(bytes32,address,address,uint8,uint256,uint256,uint256,uint256,bytes32,bytes32)")
ORDER_FILLED = "0xd543adfd945773f1a62f74f0ee55a5e3b9b1a28262980ba90b1a89f2ea84d8ee"
START_BLOCK = 84_902_353       # the V2 exchanges' deployment (31 Mar 2026); trading moved to them on 28 Apr
CATALOGUE_FROM = "2026-04-20"
CATALOGUE_V = 2                # a state.json from an older catalogue build reads the whole catalogue again
POSITIONS_READ_TO = 99_683_499  # research/tape_positions.py read every exchange up to here
CONFIRMATIONS = 64             # blocks behind the head, clear of reorgs
PART_BLOCKS = 25_000           # one fills file per ~14 hours of blocks (a release holds at most 1,000 files)
HYPERSYNC_URL = os.environ.get("HYPERSYNC_URL", "https://polygon.hypersync.xyz")
WORK = Path(os.environ.get("TAPE_DIR", "tape"))

CAT_COLS = ["tid", "token", "condition_id", "outcome_index", "outcome", "sport", "market_type", "line", "gs",
            "event_slug", "closed", "payout", "neg_risk"]
FILL_COLS = ["ts", "block", "log_index", "ex", "wallet", "role", "side", "tid", "usdc", "shares", "fee"]


# ---- catalogue ---------------------------------------------------------------------------------------------------

def event_rows(ev: dict, codes: set[str]) -> list[dict]:
    """The scored game markets of one Gamma event, one row per outcome token (no tid yet)."""
    if not GAME_SLUG.search(ev.get("slug") or ""):
        return []
    out = []
    for m in ev.get("markets") or []:
        m = {**m, "events": [{"slug": ev.get("slug"), "title": ev.get("title"), "startTime": ev.get("startTime")}]}
        r = C.parse_market(m, codes)
        if not C.is_stored_kind(r):
            continue
        gs = int(r["game_start"].timestamp()) if r["game_start"] else None
        for i, tok in enumerate(r["token_ids"]):
            out.append({"token": tok, "condition_id": r["condition_id"], "outcome_index": i,
                        "outcome": r["outcomes"][i] if i < len(r["outcomes"]) else None, "sport": r["sport"],
                        "market_type": r["market_type"], "line": r["line"], "gs": gs, "event_slug": r["event_slug"],
                        "closed": r["closed"], "payout": r["payouts"][i] if r["payouts"] and i < len(r["payouts"])
                        else None, "neg_risk": r["neg_risk"]})
    return out


def gamma_events(http: Http, since: datetime, until: datetime, step_days: int = 2):
    """Every sports event ending in [since, until), closed and open, a few days at a time. Gamma refuses offsets past
    about 2,000, so a window that runs into that is split in two and read again (events can repeat: the caller
    keeps each id once)."""
    def window(t: datetime, u: datetime, closed: str):
        offset = 0
        while True:
            page = http.get(f"{GAMMA_API}/events", {
                "tag_slug": "sports", "closed": closed, "end_date_min": t.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "end_date_max": u.strftime("%Y-%m-%dT%H:%M:%SZ"), "limit": 100, "offset": offset})
            if not isinstance(page, list):
                if "offset too large" in str(page) and u - t > timedelta(minutes=30):
                    mid = t + (u - t) / 2
                    yield from window(t, mid, closed)
                    yield from window(mid, u, closed)
                else:
                    emit("TAPE_GAMMA_ERROR", {"from": str(t), "to": str(u), "closed": closed, "offset": offset,
                                              "body": page})
                return
            yield from page
            if len(page) < 100:
                return
            offset += len(page)

    t = since
    while t < until:
        u = min(t + timedelta(days=step_days), until)
        for closed in ("true", "false"):
            yield from window(t, u, closed)
        t = u


def merge_catalogue(old: list[dict], new: list[dict]) -> list[dict]:
    """New rows replace old ones for the same token (a market settles) and keep its tid; new tokens get the next
    numbers. Old tokens Gamma no longer lists stay."""
    by_tok = {r["token"]: dict(r) for r in old}
    nxt = max((int(r["tid"]) for r in old), default=0) + 1
    for r in new:
        prev = by_tok.get(r["token"])
        if prev is not None:
            by_tok[r["token"]] = {**r, "tid": int(prev["tid"])}
        else:
            by_tok[r["token"]] = {**r, "tid": nxt}
            nxt += 1
    return sorted(by_tok.values(), key=lambda r: int(r["tid"]))


def read_csv_gz(path: Path) -> list[dict]:
    with gzip.open(path, "rt", newline="") as f:
        return list(csv.DictReader(f))


def write_csv_gz(path: Path, cols: list[str], rows) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with gzip.open(path, "wt", newline="", compresslevel=6) as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in rows:
            w.writerow([r.get(c) if isinstance(r, dict) else r[i] for i, c in enumerate(cols)])
            n += 1
    return n


def build_catalogue(rel, http: Http, old: list[dict], full: bool = False) -> list[dict]:
    codes = C.sport_codes(_GammaShim(http))
    since = datetime.fromisoformat(CATALOGUE_FROM).replace(tzinfo=timezone.utc)
    if old and not full:   # a later run: the last 10 days again (markets settle), and what's ahead
        since = max(since, datetime.now(timezone.utc) - timedelta(days=10))
    since = since.replace(minute=0, second=0, microsecond=0)
    until = (datetime.now(timezone.utc) + timedelta(days=4)).replace(minute=0, second=0, microsecond=0)
    new, seen = [], set()
    for ev in gamma_events(http, since, until):
        if ev.get("id") in seen:
            continue
        seen.add(ev.get("id"))
        new += event_rows(ev, codes)
    events = len(seen)
    cat = merge_catalogue(old, new)
    path = WORK / "catalogue.csv.gz"
    write_csv_gz(path, CAT_COLS, cat)
    if rel:
        rel.upload(path)
    emit("TAPE_CATALOGUE", {"events": events, "tokens_new_or_updated": len(new), "tokens": len(cat)})
    return cat


class _GammaShim:
    """Just enough of PolymarketClient for sbmodel.catalogue.sport_codes."""

    def __init__(self, http: Http):
        self.http = http

    def gamma_sports(self):
        body = self.http.get(f"{GAMMA_API}/sports")
        return body if isinstance(body, list) else []


# ---- chain --------------------------------------------------------------------------------------------------------

def _int(v) -> int:
    if isinstance(v, int):
        return v
    s = str(v)
    return int(s, 16) if s.startswith("0x") else int(s)


def decode_fill(topics: list[str], data: str, address: str) -> dict:
    """One OrderFilled log -> the order owner's fill. topics: [sig, orderHash, maker, taker]; data: side, tokenId,
    makerAmountFilled, takerAmountFilled, fee, builder, metadata (32 bytes each). A BUY order gives USDC and gets
    shares; a SELL order gives shares and gets USDC. Amounts have 6 decimals."""
    raw = bytes.fromhex(data[2:] if data.startswith("0x") else data)
    w = [int.from_bytes(raw[i * 32:(i + 1) * 32], "big") for i in range(5)]
    side, token, maker_amt, taker_amt, fee = w
    address = address.lower()
    taker = "0x" + topics[3][-40:].lower()
    buy = side == 0
    return {"wallet": "0x" + topics[2][-40:].lower(), "role": "t" if taker == address else "m",
            "side": "B" if buy else "S", "token": str(token),
            "usdc": (maker_amt if buy else taker_amt) / 1e6, "shares": (taker_amt if buy else maker_amt) / 1e6,
            "fee": fee / 1e6, "ex": BY_ADDRESS.get(address, "?")}


# 1: one request at a time. The stream (more) read no faster on the free tier (rate-limited) and failed with
# "inner receiver" on Dec 16.
CONCURRENCY = int(os.environ.get("TAPE_CONCURRENCY", 1))
BLOCKS_PER_DAY = 43_200        # Polygon: a block every ~2 seconds
RECENT_DAYS = int(os.environ.get("TAPE_RECENT_DAYS", 90))


def plan_ranges(state: dict, head: int) -> list[list]:
    """The block ranges still to read, in order: [from, to) with to None for "up to the head". The free HyperSync
    tier reads about 900 blocks a minute (~10 days for the whole tape), so the last RECENT_DAYS go first, once: the
    rest of the history is read after them, and the head range is kept up to date before older gaps on each run."""
    todo = [list(r) for r in state.get("todo") or [[int(state.get("next_block", START_BLOCK)), None]]]
    if state.get("recent_first") and not state.get("positions") and head > POSITIONS_READ_TO:
        # A tape from before the third exchange was added: its head range carries on where the pfills end.
        todo = [[max(a, POSITIONS_READ_TO), z] if z is None else [a, z] for a, z in todo]
        state["positions"] = True
    if RECENT_DAYS and not state.get("recent_first"):
        p = head - RECENT_DAYS * BLOCKS_PER_DAY
        p -= p % PART_BLOCKS
        a, z = todo[0]
        if z is None and a < p:
            todo = [[p, None], [a, p]] + todo[1:]
        state["recent_first"] = state["positions"] = True
    return todo


async def pages(client, query, b: int, end: int):
    """HyperSync's responses for blocks [b, end), in order. With CONCURRENCY > 1 its stream fetches block ranges in
    parallel (one request at a time spent most of the time waiting: ~1,000 blocks a minute)."""
    if CONCURRENCY > 1:
        import hypersync
        st = await client.stream(query(b, end), hypersync.StreamConfig(concurrency=CONCURRENCY,
                                                                        response_bytes_target=4_000_000))
        try:
            while True:
                res = await st.recv()
                if res is None:
                    return
                yield res
        finally:
            await st.close()
    else:
        while b < end:
            res = await client.get(query(b, end))
            yield res
            b = _int(res.next_block)


async def read_chain(rel, tid_of: dict[str, int], state: dict, deadline: float) -> dict:
    import hypersync
    from hypersync import BlockField, ClientConfig, FieldSelection, LogField, LogSelection, Query

    token = os.environ.get("HYPERSYNC_API")
    if not token:
        raise RuntimeError("tape: HYPERSYNC_API is not set (a free token from envio.dev/app/api-tokens, with "
                           "HyperSync access, as a repository secret)")
    client = hypersync.HypersyncClient(ClientConfig(url=HYPERSYNC_URL, api_token=token, max_num_retries=8))
    head = await client.get_height() - CONFIRMATIONS
    frm = int(state.get("next_block", START_BLOCK))
    fields = FieldSelection(block=[BlockField.NUMBER, BlockField.TIMESTAMP],
                            log=[LogField.BLOCK_NUMBER, LogField.LOG_INDEX, LogField.ADDRESS, LogField.TOPIC0,
                                 LogField.TOPIC1, LogField.TOPIC2, LogField.TOPIC3, LogField.DATA])
    selection = [LogSelection(address=list(EXCHANGES.values()), topics=[[ORDER_FILLED]])]

    def query(a: int, z: int):
        return Query(from_block=a, to_block=z, logs=selection, field_selection=fields)

    todo = plan_ranges(state, head)
    stats = {"from": todo[0][0] if todo else frm, "head": head, "logs": 0, "kept": 0, "parts": 0}
    calls, t0 = 0, time.time()
    unknown: dict[str, int] = {}          # this run's tokens not in the catalogue, one file per run
    unk = f"unknown-{stats['from']:09d}.csv.gz"
    while time.time() < deadline:
        i = next((k for k, (a, z) in enumerate(todo) if a < (head if z is None else min(z, head))), None)
        if i is None:
            break
        frm, z = todo[i]
        end = head if z is None else min(z, head)
        part_end = min(frm - frm % PART_BLOCKS + PART_BLOCKS, end)
        rows, b = [], frm
        async with contextlib.aclosing(pages(client, query, b, part_end)) as it:
            async for res in it:
                ts = {_int(x.number): _int(x.timestamp) for x in res.data.blocks}
                for lg in res.data.logs:
                    topics = [t for t in lg.topics if t]
                    if len(topics) < 4 or topics[0].lower() != ORDER_FILLED:
                        continue
                    stats["logs"] += 1
                    f = decode_fill(topics, lg.data, lg.address)
                    tid = tid_of.get(f["token"])
                    if tid is None:
                        unknown[f["token"]] = unknown.get(f["token"], 0) + 1
                        continue
                    bn = _int(lg.block_number)
                    rows.append((ts.get(bn), bn, _int(lg.log_index), f["ex"], f["wallet"], f["role"], f["side"], tid,
                                 round(f["usdc"], 6), round(f["shares"], 6), round(f["fee"], 6)))
                nb = _int(res.next_block)
                if nb <= b:
                    raise RuntimeError(f"tape: HyperSync made no progress at block {b}")
                b = nb
                calls += 1
                if calls % 50 == 0:
                    emit("TAPE_PROGRESS", {"block": b, "part_end": part_end, "fills": len(rows), "logs": stats["logs"],
                                           "minutes": round((time.time() - t0) / 60, 1)})
                if time.time() >= deadline:
                    break
        # The part is complete (or the time is up: keep what was read and carry on from there next run).
        part_end = b
        if part_end == frm:
            break
        name = f"fills-{frm:09d}-{part_end:09d}.csv.gz"
        write_csv_gz(WORK / name, FILL_COLS, rows)
        write_csv_gz(WORK / unk, ["token", "fills"], sorted(unknown.items(), key=lambda kv: -kv[1]))
        todo[i][0] = part_end
        todo = [r for r in todo if r[1] is None or r[0] < r[1]]
        state = {**state, "todo": todo, "next_block": todo[0][0] if todo else part_end,
                 "updated": datetime.now(timezone.utc).isoformat()}
        (WORK / "state.json").write_text(json.dumps(state))
        if rel:
            rel.upload(WORK / name)
            rel.upload(WORK / unk)
            rel.upload(WORK / "state.json")
            (WORK / name).unlink()
        stats["kept"] += len(rows)
        stats["parts"] += 1
        emit("TAPE_PART", {"file": name, "fills": len(rows), "unknown_tokens_run": len(unknown),
                           "unknown_fills_run": sum(unknown.values()), "to_head": head - part_end})
    stats["todo"] = todo
    stats["next_block"] = todo[0][0] if todo else head
    stats["more"] = any(a < (head if z is None else min(z, head)) for a, z in todo)
    return stats


# ---- run ----------------------------------------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shard", type=int, default=0)   # the backtest workflow passes these; one shard only
    ap.add_argument("--of", type=int, default=1)
    ap.add_argument("--minutes", type=float, default=float(os.environ.get("TAPE_MINUTES", 270)))
    ap.add_argument("--local", action="store_true", help="keep files in TAPE_DIR only, no release")
    a = ap.parse_args()
    t0 = time.time()
    WORK.mkdir(parents=True, exist_ok=True)
    rel = None
    if not a.local:
        from sbmodel.release import Release
        rel = Release("tape", "Sports tape", "Every fill on a Polymarket sports game since 28 Apr 2026, from the "
                      "chain (research/tape.py). Gzipped CSVs: catalogue, fills per block span, state.")
    assets = rel.assets() if rel else {}
    old, state = [], {}
    if "catalogue.csv.gz" in assets:
        old = read_csv_gz(rel.download(assets["catalogue.csv.gz"], WORK / "catalogue.csv.gz"))
    elif (WORK / "catalogue.csv.gz").exists():
        old = read_csv_gz(WORK / "catalogue.csv.gz")
    if "state.json" in assets:
        state = json.loads(rel.download(assets["state.json"], WORK / "state.json").read_text())
    elif (WORK / "state.json").exists():
        state = json.loads((WORK / "state.json").read_text())
    full = state.get("catalogue_v") != CATALOGUE_V
    cat = build_catalogue(rel, Http(8), old, full=full)
    state["catalogue_v"] = CATALOGUE_V
    tid_of = {r["token"]: int(r["tid"]) for r in cat}
    stats = asyncio.run(read_chain(rel, tid_of, state, t0 + a.minutes * 60))
    stats["minutes"] = round((time.time() - t0) / 60, 1)
    emit("TAPE_DONE", stats)
    if stats.get("more") and rel and os.environ.get("TAPE_CHAIN", "1") == "1":
        start_next_run()


def start_next_run() -> None:
    """Start the workflow again on the same branch, to carry on (GITHUB_TOKEN may start workflow_dispatch runs)."""
    import httpx
    repo, ref, wf = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_REF_NAME"), os.environ.get(
        "GITHUB_WORKFLOW_REF", "").split("@")[0].rsplit("/", 1)[-1]
    if not (repo and ref and wf):
        return
    r = httpx.post(f"https://api.github.com/repos/{repo}/actions/workflows/{wf}/dispatches", json={"ref": ref},
                   headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
                            "Accept": "application/vnd.github+json"}, timeout=30)
    emit("TAPE_NEXT_RUN", {"status": r.status_code, "workflow": wf, "ref": ref})


if __name__ == "__main__":
    main()
