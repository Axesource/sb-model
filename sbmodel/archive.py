"""Keep every row a trim deletes, outside the database, for the backtest.

Before cleanup, prune or the nightly's retention delete anything, the rows go to gzipped CSVs named
<time>-<label>-<table>.csv.gz, in research/extract.py's columns so they stack with a fresh extract, and are
attached to the repository's "archive" release. The delete commits only after every file uploaded, so a failed
upload deletes nothing. research/ reads them from the release (gh api repos/<repo>/releases/tags/archive lists
the files) or from the copy kept in the project's research/archive folder.
"""
from __future__ import annotations

import gzip
import logging
import os
import time
from pathlib import Path

import httpx

from . import config

log = logging.getLogger(__name__)

# research/extract.py's columns. Each query is completed by the caller with the joins that pick the rows to go.
PICKS = """SELECT p.wallet_id, p.token, p.first_at, p.last_at, p.buy_shares, p.buy_usdc, p.sell_shares, p.sell_usdc,
                  p.avg_price, p.n_fills, p.inplay_fills, p.live_buy_shares, p.live_buy_usdc, p.live_sell_shares,
                  p.live_sell_usdc, p.fee_est, p.lag_price, p.close_price, p.raw_clv, p.lag_clv, p.payout, p.pnl,
                  p.settled
           FROM picks p"""
TOKENS = "SELECT t.id, t.condition_id, t.outcome_index, t.outcome FROM tokens t"
MARKETS = """SELECT m.condition_id, left(m.question, 100) AS question, m.event_slug,
                    left(m.event_title, 100) AS event_title, m.sport, m.market_type, m.line,
                    extract(epoch FROM m.game_start)::bigint AS gs, m.is_game, m.neg_risk, m.fee_rate, m.closed,
                    m.payouts::text AS payouts, m.outcomes::text AS outcomes
             FROM markets m"""
SOURCES = """SELECT s.id, s.wallet, s.name, s.discovered_via::text AS discovered_via,
                    extract(epoch FROM s.first_seen)::bigint AS first_seen, s.last_synced_ts, s.sync_capped, s.heavy,
                    s.active, s.lb_pnl, s.lb_vol
             FROM sources s"""
SCORES = "SELECT sc.* FROM scores sc"
PRICE_FETCHES = "SELECT pf.token, pf.window_start, pf.window_end, pf.n_points, pf.close_price FROM price_fetches pf"

API = "https://api.github.com"
UPLOADS = "https://uploads.github.com"


def dump(conn, label: str, queries: dict[str, str]) -> list[tuple[str, Path, int]]:
    """COPY each query's rows to a gzipped CSV with a header, inside the open transaction (nothing is committed,
    so the temp tables the queries read stay). Returns (table, file, rows) for each."""
    folder = Path(config.ARCHIVE_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%dT%H%M%SZ", time.gmtime())
    out = []
    for name, sql in queries.items():
        path = folder / f"{stamp}-{label}-{name}.csv.gz"
        with gzip.open(path, "wb", compresslevel=6) as f, conn.cursor() as cur:
            with cur.copy(f"COPY ({sql}) TO STDOUT WITH (FORMAT csv, HEADER true)") as cp:
                for chunk in cp:
                    f.write(chunk)
            out.append((name, path, cur.rowcount))
    return out


def upload(paths: list[Path]) -> None:
    """Attach the files to the repository's archive release, made on first use. Raises if any file didn't land."""
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        raise RuntimeError("archive: GITHUB_TOKEN and GITHUB_REPOSITORY are needed to keep the rows before deleting")
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "sb-model/0.1"}
    with httpx.Client(headers=headers, timeout=300) as http:
        r = http.get(f"{API}/repos/{repo}/releases/tags/{config.ARCHIVE_RELEASE}")
        if r.status_code == 404:
            r = http.post(f"{API}/repos/{repo}/releases", json={
                "tag_name": config.ARCHIVE_RELEASE, "name": "Data archive", "prerelease": True,
                "body": "Rows that cleanup, prune and the nightly's retention deleted from the database, as gzipped "
                        "CSVs in research/extract.py's columns (sbmodel/archive.py)."})
        r.raise_for_status()
        release = r.json()["id"]
        for path in paths:
            data = path.read_bytes()
            u = http.post(f"{UPLOADS}/repos/{repo}/releases/{release}/assets", params={"name": path.name},
                          content=data, headers={"Content-Type": "application/gzip"})
            u.raise_for_status()
            if u.json().get("size") != len(data):
                raise RuntimeError(f"archive: {path.name} uploaded {u.json().get('size')} of {len(data)} bytes")
            log.info("archived %s (%d bytes)", path.name, len(data))


def keep(conn, label: str, queries: dict[str, str]) -> dict:
    """Archive the rows the caller is about to delete, in its open transaction. Returns rows per table. Raises if
    they couldn't be kept; the caller's transaction then rolls back and nothing is deleted."""
    files = dump(conn, label, queries)
    if any(n for _, _, n in files):
        upload([p for _, p, n in files if n])
    return {name: n for name, _, n in files}
