"""Pull each wallet's trades (incrementally) and add the ones on sports games to its per-token totals."""
from __future__ import annotations

import logging
import re
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

import httpx

from . import config
from .catalogue import is_stored_kind, parse_market, sport_codes, store_markets
from .client import PolymarketClient

log = logging.getLogger(__name__)

_COLS = ["first_at", "last_at", "buy_shares", "buy_usdc", "sell_shares", "sell_usdc", "n_fills", "inplay_fills",
         "live_buy_shares", "live_buy_usdc", "live_sell_shares", "live_sell_usdc", "fee_est"]

# Merge of new totals into an existing row (used by both statements below).
_MERGE = """
    first_at = LEAST(p.first_at, {n}.first_at),
    last_at = GREATEST(p.last_at, {n}.last_at),
    buy_shares = p.buy_shares + {n}.buy_shares,
    buy_usdc = p.buy_usdc + {n}.buy_usdc,
    sell_shares = p.sell_shares + {n}.sell_shares,
    sell_usdc = p.sell_usdc + {n}.sell_usdc,
    avg_price = (p.buy_usdc + {n}.buy_usdc) / NULLIF(p.buy_shares + {n}.buy_shares, 0),
    n_fills = p.n_fills + {n}.n_fills,
    inplay_fills = p.inplay_fills + {n}.inplay_fills,
    live_buy_shares = p.live_buy_shares + {n}.live_buy_shares,
    live_buy_usdc = p.live_buy_usdc + {n}.live_buy_usdc,
    live_sell_shares = p.live_sell_shares + {n}.live_sell_shares,
    live_sell_usdc = p.live_sell_usdc + {n}.live_sell_usdc,
    fee_est = p.fee_est + {n}.fee_est,
    settled = false,
    updated_at = CASE WHEN {n}.n_fills > 0 THEN now() ELSE p.updated_at END,
    lag_price = CASE WHEN {n}.first_at < p.first_at THEN NULL ELSE p.lag_price END,
    lag_clv = CASE WHEN {n}.first_at < p.first_at THEN NULL ELSE p.lag_clv END,
    raw_clv = CASE WHEN p.close_price IS NOT NULL
                   THEN (p.close_price - (p.buy_usdc + {n}.buy_usdc) / NULLIF(p.buy_shares + {n}.buy_shares, 0)) * 100
              END
"""

# A sync with $5+ of pre-game buys on a token creates (or adds to) the row.
UPSERT_PICK = """
INSERT INTO picks AS p (wallet_id, token, first_at, last_at, buy_shares, buy_usdc, sell_shares, sell_usdc,
                        avg_price, n_fills, inplay_fills, live_buy_shares, live_buy_usdc, live_sell_shares,
                        live_sell_usdc, fee_est, updated_at)
VALUES (%(wallet_id)s, %(token)s, %(first_at)s, %(last_at)s, %(buy_shares)s, %(buy_usdc)s, %(sell_shares)s,
        %(sell_usdc)s, %(buy_usdc)s / NULLIF(%(buy_shares)s, 0), %(n_fills)s, %(inplay_fills)s,
        %(live_buy_shares)s, %(live_buy_usdc)s, %(live_sell_shares)s, %(live_sell_usdc)s, %(fee_est)s, now())
ON CONFLICT (wallet_id, token) DO UPDATE SET""" + _MERGE.format(n="EXCLUDED")

# Smaller or in-play-only activity is added to an existing row but never creates one: those aren't
# picks, and storing them would roughly double the table.
UPDATE_PICK = """
UPDATE picks AS p SET""" + _MERGE.format(n="n") + """
FROM (SELECT %(first_at)s::bigint AS first_at, %(last_at)s::bigint AS last_at,
             %(buy_shares)s::float8 AS buy_shares, %(buy_usdc)s::float8 AS buy_usdc,
             %(sell_shares)s::float8 AS sell_shares, %(sell_usdc)s::float8 AS sell_usdc,
             %(n_fills)s::int AS n_fills, %(inplay_fills)s::int AS inplay_fills,
             %(live_buy_shares)s::float8 AS live_buy_shares, %(live_buy_usdc)s::float8 AS live_buy_usdc,
             %(live_sell_shares)s::float8 AS live_sell_shares, %(live_sell_usdc)s::float8 AS live_sell_usdc,
             %(fee_est)s::float8 AS fee_est) AS n
WHERE p.wallet_id = %(wallet_id)s AND p.token = %(token)s
"""


def aggregate(rows: list[dict], markets: dict[str, dict]) -> dict[str, dict]:
    """Sum fills per token (CLOB id), split at the game's start. markets: condition_id -> {gs, fee_rate}."""
    out: dict[str, dict] = {}
    for r in rows:
        m = markets[r["condition_id"]]
        tok = str(r["token_id"])
        a = out.get(tok)
        if a is None:
            a = out[tok] = {c: (None if c in ("first_at", "last_at") else 0) for c in _COLS}
        price, size, ts = float(r["price"]), float(r["size"]), int(r["timestamp"])
        usdc = float(r.get("usdc_size") or price * size)
        buy = r["side"].upper() == "BUY"
        if ts < m["gs"]:
            a["n_fills"] += 1
            if buy:
                a["buy_shares"] += size
                a["buy_usdc"] += usdc
                a["fee_est"] += m["fee_rate"] * price * (1 - price) * size
                a["first_at"] = ts if a["first_at"] is None else min(a["first_at"], ts)
                a["last_at"] = ts if a["last_at"] is None else max(a["last_at"], ts)
            else:
                a["sell_shares"] += size
                a["sell_usdc"] += usdc
        else:
            a["inplay_fills"] += 1
            if buy:
                a["live_buy_shares"] += size
                a["live_buy_usdc"] += usdc
            else:
                a["live_sell_shares"] += size
                a["live_sell_usdc"] += usdc
    return out


def game_markets(conn, condition_ids) -> dict[str, dict]:
    """Stored game markets among these ids, with start ts and fee rate."""
    return {r["condition_id"]: {"gs": int(r["gs"]), "fee_rate": float(r["fee_rate"])} for r in conn.execute(
        """SELECT condition_id, extract(epoch FROM game_start)::bigint AS gs, fee_rate
           FROM markets WHERE is_game AND game_start IS NOT NULL AND condition_id = ANY(%s)""",
        (list(condition_ids),))}


def write_picks(conn, wallet_id: int, aggs: dict[str, dict]) -> int:
    if not aggs:
        return 0
    ids = {r["token_id"]: r["id"] for r in conn.execute(
        "SELECT id, token_id FROM tokens WHERE token_id = ANY(%s)", (list(aggs),))}
    big, small = [], []
    for tok, a in aggs.items():
        if tok not in ids:
            continue
        row = {**a, "wallet_id": wallet_id, "token": ids[tok]}
        (big if a["buy_usdc"] >= config.MIN_PICK_USDC else small).append(row)
    with conn.cursor() as cur:
        for i in range(0, len(big), 2000):
            cur.executemany(UPSERT_PICK, big[i:i + 2000])
        for i in range(0, len(small), 2000):
            cur.executemany(UPDATE_PICK, small[i:i + 2000])
    return len(big)


class MarketClaims:
    """Every condition id seen this run: True = game, False = not a game, None = a worker is looking it up.
    Each id is looked up once per run; only games are stored in the database. Games looked up this run are
    kept (parsed) until the writer has stored them, so a wallet whose trades touch a market another worker
    looked up can still bring that market's row with it."""

    def __init__(self, known_games: set[str]):
        self.status: dict[str, bool | None] = {c: True for c in known_games}
        self.parsed: dict[str, dict] = {}
        self.cv = threading.Condition()

    def claim(self, ids) -> list[str]:
        with self.cv:
            new = [c for c in ids if c not in self.status]
            for c in new:
                self.status[c] = None
            return new

    def resolve(self, games: list[dict], others: set[str]) -> None:
        with self.cv:
            for m in games:
                self.status[m["condition_id"]] = True
                self.parsed[m["condition_id"]] = m
            self.status.update({c: False for c in others})
            self.cv.notify_all()

    def release(self, ids: list[str]) -> None:
        with self.cv:
            for c in ids:
                if self.status.get(c) is None:
                    self.status.pop(c, None)
            self.cv.notify_all()

    def wait(self, ids, timeout: float) -> list[str]:
        """Wait while other workers look these up. Returns the ids nobody holds any more (a lookup failed)."""
        end = time.time() + timeout
        with self.cv:
            while any(self.status.get(c, False) is None for c in ids) and time.time() < end:
                self.cv.wait(timeout=min(5.0, max(0.05, end - time.time())))
            return [c for c in ids if c not in self.status]

    def games(self, ids) -> list[dict]:
        """Parsed rows of games among ids that were looked up this run and aren't stored yet."""
        with self.cv:
            return [self.parsed[c] for c in ids if c in self.parsed]

    def stored(self, ids) -> None:
        with self.cv:
            for c in ids:
                self.parsed.pop(c, None)

    def is_other(self, cid: str) -> bool:
        return self.status.get(cid) is False


# A game event's slug ends with its date; "more markets" companions (totals, BTTS) add a suffix after it.
GAME_EVENT = re.compile(r"-\d{4}-\d{2}-\d{2}(-|$)")
POSITION_STATUSES = ("OPEN", "CLOSED", "REDEEMABLE", "REDEEMABLE_LOST", "MERGEABLE")
_KEEP = ("type", "side", "condition_id", "token_id", "price", "size", "usdc_size", "timestamp")


def _slim(r: dict) -> dict:
    """Only what the totals need: activity rows also carry titles, icons and profile text."""
    return {k: r.get(k) for k in _KEEP}


def heavy_rows(client: PolymarketClient, wallet: str, since_ts: int) -> tuple[list[dict], bool]:
    """For a wallet whose trade feed is too long to read: find the sports games it bet through its
    positions, then read only those games' trades. Returns (rows, capped)."""
    conds: set[str] = set()
    seen = 0
    for status in POSITION_STATUSES:
        n = 0
        try:
            for p in client.positions_since(wallet, status, since_ts + 1, config.HEAVY_MAX_POSITIONS):
                n += 1
                if p.get("condition_id") and GAME_EVENT.search(p.get("event_slug") or ""):
                    conds.add(p["condition_id"])
        except httpx.HTTPStatusError as e:
            log.warning("positions %s %s: %s", wallet, status, e)
        if n >= config.HEAVY_MAX_POSITIONS:
            return [], True
        seen += n
    rows: list[dict] = []
    ids = sorted(conds)
    for i in range(0, len(ids), 20):
        for r in client.activity_in(wallet, ids[i:i + 20], since_ts + 1):
            rows.append(_slim(r))
            if len(rows) >= config.HEAVY_MAX_FILLS:
                return [], True
    log.info("heavy wallet %s by positions: %d positions, %d on games, %d trades", wallet, seen, len(conds),
             len(rows))
    return rows, False


def wallet_rows(client: PolymarketClient, wallet: str, since_ts: int, heavy_slots) -> tuple[list[dict], bool, bool]:
    """The wallet's new trades. Returns (rows, heavy, capped).

    The first MAX_FILLS_PER_WALLET_RUN trades are kept whatever the market (Gamma decides which are games).
    Past that the wallet is heavy: only a few heavy wallets are read at a time, and from there on only trades
    whose event slug looks like a game are kept. If the whole feed would run past HEAVY_MAX_STREAM trades,
    reading it is too slow, so the wallet's positions are used to read just its games instead."""
    rows: list[dict] = []
    feed = client.activity(wallet, since_ts + 1, config.HEAVY_MAX_STREAM)
    n = 0
    for r in feed:
        n += 1
        rows.append(_slim(r))
        if n >= config.MAX_FILLS_PER_WALLET_RUN:
            break
    if n < config.MAX_FILLS_PER_WALLET_RUN:
        return rows, False, False
    with heavy_slots:
        span = max(int(rows[-1]["timestamp"] or 0) - since_ts, 1)
        estimate = n * max(time.time() - since_ts, span) / span
        if estimate <= config.HEAVY_MAX_STREAM:
            newest = None
            for r in feed:
                n += 1
                newest = r.get("timestamp")
                if GAME_EVENT.search(r.get("event_slug") or ""):
                    rows.append(_slim(r))
                    if len(rows) >= config.HEAVY_MAX_FILLS + config.MAX_FILLS_PER_WALLET_RUN:
                        return [], True, True
            if n < config.HEAVY_MAX_STREAM:
                if newest is not None:  # trades skipped as non-games still count as read
                    rows.append({"type": "READ", "timestamp": newest})
                log.info("heavy wallet %s by feed: %d trades read, %d kept", wallet, n, len(rows))
                return rows, True, False
        # The feed is too long to read: let the positions name the games, and read just those.
        rows, capped = heavy_rows(client, wallet, since_ts)
        return rows, True, capped


def fetch_wallet(client: PolymarketClient, wallet: str, since_ts: int, claims: MarketClaims, heavy_slots=None):
    """Runs in a worker thread: the wallet's new trades plus catalogue rows for the games among them that
    were looked up this run and aren't stored yet. Returns (rows, capped, markets, heavy)."""
    rows, heavy, capped = wallet_rows(client, wallet, since_ts, heavy_slots or threading.BoundedSemaphore(1))
    if capped:  # too many even on sports games alone: a bot, not tracked
        return [], True, [], True
    read_to = max((int(r["timestamp"]) for r in rows if r.get("timestamp") is not None), default=None)
    rows = [r for r in rows if (r.get("type") or "TRADE") == "TRADE" and r.get("token_id") and r.get("condition_id")]
    conds = {r["condition_id"] for r in rows}
    if read_to is not None:
        rows.append({"type": "READ", "timestamp": read_to})  # newest trade read, for the sync marker
    codes = sport_codes(client)
    for _ in range(3):
        new = claims.claim(conds)
        try:
            for i in range(0, len(new), 40):
                batch = new[i:i + 40]
                got = [parse_market(m, codes) for m in client.gamma_markets(batch)]
                games = [m for m in got if is_stored_kind(m) and m["game_start"]]
                claims.resolve(games, set(batch) - {m["condition_id"] for m in games})
        except Exception:
            claims.release(new)
            raise
        if not claims.wait(conds, timeout=300):
            break
    return rows, False, claims.games(conds), heavy


def store_wallet(conn, wallet: str, wallet_id: int, rows: list[dict], capped: bool, markets: list[dict],
                 claims: MarketClaims, heavy: bool = False) -> int:
    """Add one wallet's new fills to its totals. Returns the number of fills used.

    markets are games looked up this run that aren't stored yet. One is stored only when this wallet holds a
    pick in it ($5+ of pre-game buys on a token); until then it stays with the run's lookups, so a later wallet
    can still store it. Smaller fills on a market nobody picked would change nothing, so they're dropped."""
    trades = [r for r in rows if r.get("type") != "READ"]
    games = game_markets(conn, {r["condition_id"] for r in trades})
    fresh = {m["condition_id"]: m for m in markets if m["condition_id"] not in games and m.get("game_start")}
    for c, m in fresh.items():
        games[c] = {"gs": int(m["game_start"].timestamp()), "fee_rate": float(m["fee_rate"] or 0)}
    use = [r for r in trades if r["condition_id"] in games]
    lost = sum(1 for r in trades if r["condition_id"] not in games and not claims.is_other(r["condition_id"]))
    if lost:
        log.warning("%s: %d fills on markets whose lookup didn't finish; skipped", wallet, lost)
    aggs = aggregate(use, games)
    cond_of = {str(r["token_id"]): r["condition_id"] for r in use}
    needed = {cond_of[t] for t, a in aggs.items() if a["buy_usdc"] >= config.MIN_PICK_USDC} & set(fresh)
    if needed:
        store_markets(conn, [fresh[c] for c in needed])
    write_picks(conn, wallet_id, aggs)
    newest = max((int(r["timestamp"]) for r in rows), default=None)
    conn.execute("""UPDATE sources SET last_synced_ts = GREATEST(last_synced_ts, COALESCE(%s, last_synced_ts)),
                    last_sync_at = now(), sync_capped = %s, active = NOT %s, heavy = heavy OR %s
                    WHERE wallet = %s""",
                 (newest, capped, capped, heavy, wallet))
    conn.commit()  # totals and the sync marker commit together, so a crash can't double-count
    claims.stored(needed)
    return len(use)


def sync_all(conn, client: PolymarketClient, limit: int | None = None, deadline: float | None = None,
             only: list[str] | None = None) -> dict:
    """Read every active wallet's new trades, or only the wallets named in only. Wallets already read go first,
    stalest first, so the scored ones stay current. First reads come after them, the likeliest tails first: on a
    recent profit board (month or week), then by lifetime sports profit, so the ones worth most get the room when
    the database is near its limit. A wallet read before that had no trades (last_synced_ts still 0) is not a first
    read: it holds nothing yet, so it is read every run and shows up as soon as it bets, full database or not."""
    floor = int(time.time()) - config.LOOKBACK_DAYS * 86400
    wallets = conn.execute(
        """SELECT wallet, id, heavy, since, first_read
           FROM (SELECT *, GREATEST(last_synced_ts, %s) AS since,
                        last_sync_at IS NULL OR (heavy AND last_synced_ts = 0) AS first_read FROM sources) s
           WHERE active AND (%s::text[] IS NULL OR wallet = ANY(%s::text[]))
           ORDER BY first_read,
                    CASE WHEN first_read
                         THEN NOT coalesce(discovered_via && ARRAY['lb:month:pnl', 'lb:week:pnl'], false) END,
                    CASE WHEN first_read THEN lb_pnl END DESC NULLS LAST,
                    last_sync_at NULLS FIRST, wallet
           LIMIT %s""",
        (floor, only, only, limit or 1_000_000)).fetchall()
    stats = {"wallets": 0, "fills": 0, "capped": 0, "heavy": 0, "held_back": 0}
    # A hand review (only) reads its wallets in full past the usual limit, up to a higher one
    stop_mb = config.DB_STOP_NEW_MB if only is None else config.DB_REVIEW_MAX_MB
    full = [database_mb(conn) >= stop_mb]
    claims = MarketClaims({r["condition_id"] for r in conn.execute("SELECT condition_id FROM markets")})
    sport_codes(client)
    heavy_slots = threading.BoundedSemaphore(config.HEAVY_WORKERS)
    # Network in threads; one writer connection on the main thread. Keep only a few wallets in flight:
    # finished downloads wait in memory until the writer stores them, and the writer is the slower side.
    queue = list(wallets)
    with ThreadPoolExecutor(max_workers=config.WORKERS) as pool:
        futs = {}

        def refill():
            while queue and len(futs) < config.WORKERS * 2:
                w = queue.pop(0)
                if full[0] and w["first_read"]:
                    stats["held_back"] += 1  # read in full later, once there is room
                    continue
                futs[pool.submit(_guarded_fetch, client, w["wallet"], w["since"], deadline, claims,
                                 heavy_slots)] = w

        refill()
        while futs:
            done, _ = wait(futs, return_when=FIRST_COMPLETED)
            for f in done:
                w = futs.pop(f)
                try:
                    res = f.result()
                except Exception as e:
                    log.warning("sync %s failed: %s", w["wallet"], e)
                    continue
                if res is None:
                    continue
                rows, capped, markets, heavy = res
                stats["fills"] += store_wallet(conn, w["wallet"], w["id"], rows, capped, markets, claims, heavy)
                stats["wallets"] += 1
                stats["capped"] += int(capped)
                stats["heavy"] += int(heavy)
                if stats["wallets"] % 25 == 0:
                    log.info("synced %d/%d wallets, %d sports fills", stats["wallets"], len(wallets), stats["fills"])
                    if not full[0] and database_mb(conn) >= stop_mb:
                        full[0] = True
                        log.warning("database past %d MB: no more first-time reads this run", stop_mb)
            refill()
    return stats


def database_mb(conn) -> float:
    mb = conn.execute("SELECT pg_database_size(current_database()) / 1048576.0 AS mb").fetchone()["mb"]
    conn.commit()
    return float(mb)


def _guarded_fetch(client, wallet, since, deadline, claims, heavy_slots=None):
    if deadline and time.time() > deadline:
        return None
    return fetch_wallet(client, wallet, since, claims, heavy_slots)
