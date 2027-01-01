"""The trades our own forecast learns from (sbmodel/forecast_learn.py) and its models, on the repository's `forecast` release.

The release grows by parts, and nothing on it is ever changed. A part is every scored market of the games that started after
the last part's end and up to its own (epoch seconds, in its files' names), in three parquet files:

  wallets-<end>.parquet       the bettors no earlier part has: w (their number), wallet
  trades-<end>[-n].parquet    every order filled in those markets before the start: mid (the market's number), seq (the order
                              they happened in), ts, w, tk (it took a price; else it was resting), buy, oi (the outcome, 0 or 1),
                              px, usd
  markets-<end>.parquet       mid, cond, ev, sport, mt, line, o0, o1, leg, gs, pay0, as forecast_inputs.describe wants them

The markets go up last: a part without them isn't read, as the run that was writing it died, and the next run covers the same
games. The first part was made from the chain (research/calls/seed.py) and each refit adds one from the public trades feed, if a
new game has started since the last one's end. A refit also adds its model-<made>.npz, and the live scan takes the newest.
"""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from . import forecast_feed
from .client import PolymarketClient
from .release import Release

log = logging.getLogger(__name__)

TAG = "forecast"
TITLE = "Price forecast"
BODY = ("What the price forecast (sbmodel/forecast.py) learns from: every order filled on Polymarket's scored sports markets before "
        "their games started, in parts (sbmodel/forecast_store.py), and the model of each weekly refit.")
REFIT_DAYS = 6                 # a refit is due when the newest model is this old
SETTLED_HOURS = 6              # a game goes in this long after its start, when the feed and the result are there
READ_AT_ONCE = 400             # markets read before their trades are written, so memory stays small
MARKET_COLS = ("mid INTEGER, cond VARCHAR, ev VARCHAR, sport VARCHAR, mt VARCHAR, line DOUBLE, o0 VARCHAR, o1 VARCHAR, leg INTEGER, "
               "gs BIGINT, pay0 DOUBLE")
TRADE_COLS = "mid INTEGER, seq BIGINT, ts INTEGER, w INTEGER, tk BOOLEAN, buy BOOLEAN, oi TINYINT, px FLOAT, usd FLOAT"
WALLET_COLS = "w INTEGER, wallet VARCHAR"


def ends(names) -> list[int]:
    """The ends of the parts that are whole, in order."""
    return sorted(int(m[1]) for n in names if (m := re.fullmatch(r"markets-(\d+)\.parquet", n)))


def newest_model(names) -> str | None:
    return max((n for n in names if re.fullmatch(r"model-\d{8}T\d{6}Z\.npz", n)), default=None)


def model_time(name: str) -> float:
    return datetime.strptime(name[6:-4], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).timestamp()


def download(rel: Release, store: Path) -> list[int]:
    """Every whole part, into the folder. Returns their ends."""
    assets = rel.assets()
    whole = ends(assets)
    for name, asset in assets.items():
        m = re.fullmatch(r"(?:markets|trades|wallets)-(\d+)(?:-\d+)?\.parquet", name)
        if m and int(m[1]) in whole and not (store / name).exists():
            rel.download(asset, store / name)
    return whole


def write(con, table: str, path: Path, order: str) -> Path:
    con.execute(f"COPY (SELECT * FROM {table} ORDER BY {order}) TO '{path}' (FORMAT parquet, COMPRESSION zstd)")
    return path


def add_part(store: Path, client: PolymarketClient, after: int, end: int) -> list[Path]:
    """The games that started after `after` and up to `end`, read from the public feeds into a part of their own. Returns its
    files in the order they are to go up: none if no new game started, and the next refit then covers the same hours again."""
    import duckdb
    t0, con = time.time(), duckdb.connect()
    con.execute(f"CREATE TABLE markets ({MARKET_COLS}); CREATE TABLE trades ({TRADE_COLS}); CREATE TABLE wallets ({WALLET_COLS})")
    numbers = dict(con.execute(f"SELECT wallet, w FROM read_parquet('{store}/wallets-*.parquet')").fetchall())
    seen = {c for c, in con.execute(f"SELECT cond FROM read_parquet('{store}/markets-*.parquet')").fetchall()}
    first_market, = con.execute(f"SELECT max(mid) + 1 FROM read_parquet('{store}/markets-*.parquet')").fetchone()
    next_wallet = max(numbers.values()) + 1
    ms = [m for m in forecast_feed.markets(client, after, end, closed=(True, False)) if m["cond"] not in seen]   # a game moved later
    if not ms:
        log.info("store: no new games up to %s", datetime.fromtimestamp(end, timezone.utc))
        return []
    con.executemany("INSERT INTO markets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", [
        (first_market + i, *(m[k] for k in ("cond", "ev", "sport", "mt", "line", "o0", "o1", "leg", "gs", "pay0"))) for i, m in enumerate(ms)])
    n = 0
    for a in range(0, len(ms), READ_AT_ONCE):
        rows, new = [], []
        for k, (i, ts, taker, buy, oi, price, size, wallet) in enumerate(forecast_feed.trades(client, ms[a:a + READ_AT_ONCE])):
            if wallet not in numbers:
                numbers[wallet] = next_wallet
                new.append((next_wallet, wallet))
                next_wallet += 1
            rows.append((first_market + a + i, ts * 1_000_000 + k % 1_000_000, ts, numbers[wallet], taker, buy, oi, price, price * size))
        _insert(con, "trades", rows)
        _insert(con, "wallets", new)
        n += len(rows)
        log.info("store: %d of %d markets, %d trades before their start (%.0f s)", min(a + READ_AT_ONCE, len(ms)), len(ms), n, time.time() - t0)
    return [write(con, "wallets", store / f"wallets-{end}.parquet", "w"), write(con, "trades", store / f"trades-{end}.parquet", "mid, seq"),
            write(con, "markets", store / f"markets-{end}.parquet", "mid")]


def _insert(con, table: str, rows: list[tuple]) -> None:
    """Many rows at once (executemany goes one by one)."""
    import pandas as pd
    if rows:
        df = pd.DataFrame(rows)  # noqa: F841  (read by name in the next line)
        con.execute(f"INSERT INTO {table} SELECT * FROM df")


def refresh(store: Path, force: bool = False, now: float | None = None) -> Release | None:
    """The whole store in the folder, with the games played since its last part added to it and to the release. None if the
    newest model is less than REFIT_DAYS old and nothing is forced."""
    now, rel = now or time.time(), Release(TAG)
    model = newest_model(rel.assets())
    if model and now - model_time(model) < REFIT_DAYS * 86400 and not force:
        log.info("refit: not due, the newest model is %s", model)
        return None
    store.mkdir(parents=True, exist_ok=True)
    t0, have = time.time(), download(rel, store)
    if not have:
        raise RuntimeError("forecast store: the release has no whole part; research/calls/seed.py makes the first one")
    log.info("store: %d parts to %s (%.0f s)", len(have), datetime.fromtimestamp(have[-1], timezone.utc), time.time() - t0)
    end = int(now) // 3600 * 3600 - SETTLED_HOURS * 3600
    if end > have[-1]:
        for path in add_part(store, PolymarketClient(), have[-1], end):
            rel.upload(path, replace=False)
    return rel
