"""Shared helpers for the research jobs: a read-only database session and plain HTTP getters."""
from __future__ import annotations

import gzip
import json
import os
import random
import threading
import time
from pathlib import Path

import httpx
import psycopg

OUT = Path(os.environ.get("RESEARCH_OUT", "out"))
DATA_API = "https://data-api.polymarket.com"
CLOB_API = "https://clob.polymarket.com"
GAMMA_API = "https://gamma-api.polymarket.com"


def connect_readonly() -> psycopg.Connection:
    """Every transaction on this session is READ ONLY, so a bug here cannot change the live data."""
    url = os.environ["DATABASE_URL"].strip().strip("'\"")
    conn = psycopg.connect(url, autocommit=False, prepare_threshold=None)
    conn.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
    conn.execute("SET default_transaction_read_only = on")
    conn.execute("SET statement_timeout = '20min'")
    conn.commit()
    assert conn.execute("SHOW transaction_read_only").fetchone()[0] == "on"
    return conn


def copy_out(conn: psycopg.Connection, sql: str, name: str) -> int:
    """COPY a query's rows to OUT/<name>.csv.gz (with a header). Returns the size in bytes."""
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{name}.csv.gz"
    with gzip.open(path, "wb", compresslevel=6) as f, conn.cursor() as cur:
        with cur.copy(f"COPY ({sql}) TO STDOUT WITH (FORMAT csv, HEADER true)") as cp:
            for chunk in cp:
                f.write(chunk)
    conn.commit()
    return path.stat().st_size


class Limiter:
    def __init__(self, per_sec: float):
        self.gap = 1.0 / per_sec
        self.next = time.monotonic()
        self.lock = threading.Lock()

    def wait(self):
        with self.lock:
            now = time.monotonic()
            at = max(now, self.next)
            self.next = at + self.gap
        if at > now:
            time.sleep(at - now)


class Http:
    def __init__(self, per_sec: float = 12.0):
        self.c = httpx.Client(timeout=30.0, headers={"User-Agent": "sb-model-research/0.1"})
        self.lim = Limiter(per_sec)
        self.calls = 0

    def get(self, url: str, params=None, tries: int = 5):
        for attempt in range(tries):
            self.lim.wait()
            self.calls += 1
            try:
                r = self.c.get(url, params=params)
            except httpx.HTTPError as e:
                if attempt == tries - 1:
                    raise
                time.sleep(2 ** attempt + random.random())
                continue
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(max(float(r.headers.get("retry-after", 0) or 0), 2 ** attempt) + random.random())
                continue
            if r.status_code >= 400:
                return {"_status": r.status_code, "_text": r.text[:300]}
            try:
                return r.json()
            except ValueError:
                return {"_status": r.status_code, "_text": r.text[:300]}
        return {"_status": "gave_up"}


def emit(tag: str, obj) -> None:
    """One result line in the job log, easy to grep: TAG|{json}."""
    print(f"{tag}|" + json.dumps(obj, default=str), flush=True)


def paged(http: Http, url: str, params: dict, max_pages: int = 50) -> list:
    """Rows across the Data API's cursor pages ({"data": [...], "pagination": {"has_more", "next_cursor"}})."""
    rows, q = [], dict(params)
    for _ in range(max_pages):
        body = http.get(url, q)
        if not isinstance(body, dict) or "_status" in body:
            break
        rows += body.get("data") or []
        pag = body.get("pagination") or {}
        cur = pag.get("next_cursor")
        if not pag.get("has_more") or not cur or not body.get("data"):
            break
        q = {k: v for k, v in params.items() if k != "limit"}
        q["cursor"] = cur
    return rows


def shard_args():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--shard", type=int, default=0)
    ap.add_argument("--of", type=int, default=1)
    a, _ = ap.parse_known_args()
    return a.shard, a.of
