"""End-to-end test against a local Postgres with a fake Polymarket client.

Run: TEST_DATABASE_URL=postgresql://... pytest -q
Payload shapes mirror real Data API v2 / Gamma responses captured on 2026-12-05.
"""
import json
import os
import time

import pytest

from sbmodel import catalogue, db, picks, scoring, sync, validate
from sbmodel.catalogue import parse_market, parse_ts

NOW = int(time.time())
T1 = NOW - 3 * 86400          # NBA game start (settled)
T2 = NOW - 2 * 86400          # NHL game start (settled)
T4 = NOW + 86400              # future game


def gm(cid, q, slug, gst, tokens, outcomes, closed=False, prices=("0.5", "0.5"), smt="moneyline"):
    return {"conditionId": cid, "question": q, "slug": slug, "gameStartTime": gst, "sportsMarketType": smt,
            "outcomes": json.dumps(list(outcomes)), "clobTokenIds": json.dumps(list(tokens)),
            "outcomePrices": json.dumps(list(prices)), "closed": closed, "negRisk": False, "feesEnabled": True,
            "feeSchedule": {"exponent": 1, "rate": 0.05, "rebateRate": 0.15, "takerOnly": True},
            "events": [{"slug": slug, "title": q, "startTime": gst}]}


def iso(ts):
    return time.strftime("%Y-%m-%d %H:%M:%S+00", time.gmtime(ts))


MARKETS = {
    "0xm1": gm("0xm1", "Spurs vs. Mavericks", "nba-sas-dal-x", iso(T1), ["t1a", "t1b"], ["Spurs", "Mavericks"],
               closed=True, prices=("1", "0")),
    "0xm2": gm("0xm2", "Sharks vs. Islanders", "nhl-sj-nyi-x", iso(T2), ["t2a", "t2b"], ["Sharks", "Islanders"],
               closed=True, prices=("0", "1")),
    "0xm3": {"conditionId": "0xm3", "question": "BTC up?", "slug": "btc-up", "outcomes": '["Up","Down"]',
             "clobTokenIds": '["t3a","t3b"]', "outcomePrices": '["1","0"]', "closed": True, "events": []},
    "0xm4": gm("0xm4", "Jets vs. Canadiens", "nhl-wpg-mon-x", iso(T4), ["t4a", "t4b"], ["Jets", "Canadiens"]),
}


def fill(w, cid, tok, side, price, size, ts, tx):
    return {"type": "TRADE", "proxy_wallet": w, "condition_id": cid, "token_id": tok, "side": side, "price": price,
            "size": size, "usdc_size": round(price * size, 6), "timestamp": ts, "transaction_hash": tx}


A = "0xaaaa"
B = "0xbbbb"
ACTIVITY = {
    A: [
        fill(A, "0xm1", "t1a", "BUY", 0.50, 100, T1 - 7200, "tx1"),
        fill(A, "0xm1", "t1a", "BUY", 0.52, 100, T1 - 3000, "tx2"),
        fill(A, "0xm1", "t1a", "SELL", 0.80, 50, T1 + 1800, "tx3"),       # in-play: not part of the pick
        fill(A, "0xm2", "t2a", "BUY", 0.40, 250, T2 - 5000, "tx4"),
        fill(A, "0xm3", "t3a", "BUY", 0.50, 100, T2 - 5000, "tx5"),       # not sports
        fill(A, "0xm4", "t4a", "BUY", 0.45, 100, NOW - 600, "tx6"),       # open game
    ],
    B: [
        fill(B, "0xm1", "t1b", "BUY", 0.47, 200, T1 - 100, "tx7"),
    ],
}

PRICES = {  # token -> [(ts, price)]
    "t1a": [(T1 - 7300, 0.50), (T1 - 6600, 0.52), (T1 - 2400, 0.53), (T1 - 60, 0.55), (T1 + 600, 0.80)],
    "t1b": [(T1 - 7300, 0.50), (T1 - 600, 0.47), (T1 - 60, 0.45)],
    "t2a": [(T2 - 6000, 0.40), (T2 - 4400, 0.41), (T2 - 60, 0.38)],
}


class FakeClient:
    calls = 0

    def activity(self, wallet, start, max_rows):
        return iter([r for r in ACTIVITY.get(wallet, []) if r["timestamp"] >= start][:max_rows])

    def gamma_markets(self, ids):
        return [MARKETS[c] for c in ids if c in MARKETS]

    def gamma_sports(self):
        return [{"sport": "nba"}, {"sport": "nhl"}]

    def price_history(self, token_id, start, end, bucket):
        return [{"timestamp": t, "price": p} for t, p in PRICES.get(token_id, []) if start <= t < end]

    def positions(self, wallet, ids, status):
        if status != "CLOSED" or wallet != A:
            return []
        out = []
        if "0xm1" in ids:  # 200 sh bought for 102, 50 sold for 40, 150 redeemed at 1
            out.append({"condition_id": "0xm1", "token_id": "t1a", "total_pnl": 150 + 40 - 102})
        if "0xm2" in ids:
            out.append({"condition_id": "0xm2", "token_id": "t2a", "total_pnl": -100})
        return out


def picks_of(conn, wallet):
    return conn.execute(
        """SELECT p.*, t.token_id FROM picks p JOIN sources s ON s.id = p.wallet_id JOIN tokens t ON t.id = p.token
           WHERE s.wallet = %s ORDER BY t.token_id""", (wallet,)).fetchall()


@pytest.fixture()
def conn():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set")
    c = db.connect(url)
    c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    c.commit()
    db.init_schema(c)
    catalogue._sport_codes = None
    yield c
    c.close()


def test_parse_market_real_shapes():
    m = parse_market(MARKETS["0xm1"], {"nba"})
    assert m["is_game"] and m["sport"] == "nba" and m["closed"] and m["payouts"] == [1.0, 0.0]
    assert m["token_ids"] == ["t1a", "t1b"] and m["fee_rate"] == 0.05
    assert parse_ts("2026-12-06 00:00:00+00").isoformat() == "2026-12-06T00:00:00+00:00"
    assert not parse_market(MARKETS["0xm3"], {"nba"})["is_game"]
    unresolved = dict(MARKETS["0xm2"], outcomePrices='["0.62","0.38"]')
    assert not parse_market(unresolved, set())["closed"]


def test_price_at():
    pts = [(100, 0.4), (200, 0.5)]
    assert picks.price_at(pts, 150) == 0.4
    assert picks.price_at(pts, 200) == 0.5
    assert picks.price_at(pts, 50) == 0.4      # within 15 min before first point
    assert picks.price_at(pts, -2000) is None


def test_end_to_end(conn, monkeypatch):
    from sbmodel import config
    monkeypatch.setattr(config, "MIN_SETTLED", 1)
    client = FakeClient()
    for w in (A, B):
        conn.execute("INSERT INTO sources (wallet) VALUES (%s)", (w,))
    conn.commit()

    st = sync.sync_all(conn, client)
    assert st["wallets"] == 2
    assert st["fills"] == 6                               # btc fill dropped
    assert conn.execute("SELECT count(*) AS n FROM markets").fetchone()["n"] == 3   # btc not stored

    picks.settle_picks(conn)
    assert picks.fetch_prices(conn, client) == 3          # t4a game not started

    rows = {r["token_id"]: r for r in picks_of(conn, A)}
    p1 = rows["t1a"]
    assert float(p1["buy_shares"]) == 200 and float(p1["avg_price"]) == pytest.approx(0.51)
    assert p1["n_fills"] == 2 and p1["inplay_fills"] == 1
    assert float(p1["payout"]) == 1.0
    fee = 0.05 * (0.5 * 0.5 * 100 + 0.52 * 0.48 * 100)
    assert float(p1["pnl"]) == pytest.approx(200 - 102 - fee)
    assert float(p1["close_price"]) == 0.55
    assert float(p1["lag_price"]) == 0.52                 # price 10 min after first entry
    assert float(p1["raw_clv"]) == pytest.approx(4.0)
    assert float(p1["lag_clv"]) == pytest.approx(3.0)

    p2 = rows["t2a"]
    assert float(p2["payout"]) == 0.0 and float(p2["pnl"]) < -100
    assert float(p2["raw_clv"]) == pytest.approx(-2.0)

    assert not rows["t4a"]["settled"] and rows["t4a"]["close_price"] is None

    pb = picks_of(conn, B)[0]
    assert float(pb["lag_price"]) == 0.45                 # lag capped at game start
    assert float(pb["raw_clv"]) == pytest.approx(-2.0)

    roles = scoring.score_all(conn)
    assert sum(roles.values()) == 2
    sa = conn.execute("SELECT * FROM scores WHERE wallet = %s", (A,)).fetchone()
    assert sa["n_settled"] == 2 and sa["wins"] == 1 and sa["losses"] == 1
    assert sa["by_sport"]["nba"]["settled"] == 1
    assert float(sa["shrunk_edge"]) == pytest.approx(float(sa["lag_clv"]) * 2 / 152, abs=1e-3)
    report = scoring.summary(conn)
    assert report["coverage"]["picks"] >= 2 and report["by_market_type"]

    # Nothing left to fetch; a wallet found later on an old game triggers one refetch.
    assert picks.fetch_prices(conn, client) == 0
    C = "0xcccc"
    ACTIVITY[C] = [fill(C, "0xm2", "t2b", "BUY", 0.60, 100, T2 - 4000, "tx8")]
    conn.execute("INSERT INTO sources (wallet) VALUES (%s)", (C,))
    conn.commit()
    PRICES["t2b"] = [(T2 - 6000, 0.60), (T2 - 60, 0.62)]
    sync.sync_all(conn, client)
    picks.settle_picks(conn)
    assert picks.fetch_prices(conn, client) == 1
    pc = picks_of(conn, C)[0]
    assert float(pc["raw_clv"]) == pytest.approx(2.0) and float(pc["payout"]) == 1.0
    assert picks.fetch_prices(conn, client) == 0
    del ACTIVITY[C]

    # Incremental: a second sync adds nothing.
    assert sync.sync_all(conn, client)["fills"] == 0

    res = validate.validate(conn, client, n_wallets=5)
    va = next(r for r in res if r["wallet"] == A)
    assert va["tokens"] == 2 and va["pass"], va


def test_flags():
    base = {"condition_id": "c", "settled": True, "buy_usdc": 10, "pnl": 0.1, "payout": 1, "raw_clv": 0,
            "lag_clv": 0, "sport": "nba", "buy_shares": 20, "sell_shares": 0, "lag_price": None}
    arb = [dict(base, avg_price=0.98, condition_id=f"c{i}") for i in range(10)]
    assert "arb_bot" in scoring.score_wallet(arb, 10, 0, False)["flags"]
    mm = [dict(base, avg_price=0.5, condition_id=f"c{i // 2}") for i in range(10)]
    s = scoring.score_wallet(mm, 10, 0, False)
    assert "market_maker" in s["flags"] and s["role"] == "excluded"


def test_discover_upsert(conn):
    from sbmodel import discover
    discover._add(conn, "0xABC", "n", "", "lb:month:pnl")
    discover._add(conn, "0xabc", None, "handle", "lb:all:pnl")
    discover._add(conn, "0xabc", None, None, "lb:all:pnl")
    r = conn.execute("SELECT * FROM sources").fetchone()
    assert r["discovered_via"] == ["lb:month:pnl", "lb:all:pnl"] and r["x_handle"] == "handle" and r["name"] == "n"


def test_incremental_totals_and_migration(conn):
    client = FakeClient()
    W = "0xdddd"
    ACTIVITY[W] = [fill(W, "0xm4", "t4a", "BUY", 0.40, 100, NOW - 900, "ty1")]
    conn.execute("INSERT INTO sources (wallet) VALUES (%s)", (W,))
    conn.commit()
    sync.sync_all(conn, client)
    ACTIVITY[W].append(fill(W, "0xm4", "t4a", "BUY", 0.50, 100, NOW - 300, "ty2"))
    sync.sync_all(conn, client)
    sync.sync_all(conn, client)  # nothing new: totals unchanged
    p = picks_of(conn, W)[0]
    assert p["buy_shares"] == 200 and p["buy_usdc"] == pytest.approx(90) and p["avg_price"] == pytest.approx(0.45)
    assert p["n_fills"] == 2 and p["first_at"] == NOW - 900 and p["last_at"] == NOW - 300
    # A small later buy is merged into the existing row; a small buy alone creates nothing.
    ACTIVITY[W].append(fill(W, "0xm4", "t4a", "BUY", 0.50, 4, NOW - 200, "ty3"))
    ACTIVITY[W].append(fill(W, "0xm4", "t4b", "BUY", 0.50, 4, NOW - 200, "ty4"))
    sync.sync_all(conn, client)
    ps = picks_of(conn, W)
    assert len(ps) == 1 and ps[0]["buy_shares"] == 204 and ps[0]["n_fills"] == 3
    del ACTIVITY[W]

    # An old database with the raw fills table is migrated and resynced.
    conn.execute("CREATE TABLE fills (x int)")
    conn.commit()
    db.init_schema(conn)
    assert conn.execute("SELECT to_regclass('public.fills') AS t").fetchone()["t"] is None
    assert conn.execute("SELECT count(*) AS n FROM picks").fetchone()["n"] == 0
    assert conn.execute("SELECT max(last_synced_ts) AS m FROM sources").fetchone()["m"] == 0


def test_flipped_and_off_market_picks_do_not_count():
    base = {"settled": True, "buy_usdc": 10, "pnl": 1, "payout": 1, "raw_clv": 1, "lag_clv": 1, "sport": "nba",
            "buy_shares": 20, "sell_shares": 0, "avg_price": 0.5, "lag_price": 0.5}
    good = [dict(base, condition_id=f"g{i}") for i in range(10)]
    # bought at 2c, sold at 98c minutes later, while the market was near 50c: a transfer between accounts
    wash = [dict(base, condition_id=f"w{i}", avg_price=0.02, lag_price=0.49, raw_clv=97, lag_clv=50,
                 sell_shares=0) for i in range(5)]
    flips = [dict(base, condition_id=f"f{i}", sell_shares=20) for i in range(3)]
    s = scoring.score_wallet(good + wash + flips, 18, 0, False)
    assert s["n_clv"] == 10 and s["lag_clv"] == 1 and "wash" in s["flags"] and s["role"] == "excluded"
    s = scoring.score_wallet(good + flips, 13, 0, False)
    assert s["n_clv"] == 10 and s["flags"] == []
    s = scoring.score_wallet(flips * 3 + good[:2], 11, 0, False)
    assert "flipper" in s["flags"]

