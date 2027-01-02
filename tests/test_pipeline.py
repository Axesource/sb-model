"""End-to-end test against a local Postgres with a fake Polymarket client.

Run: TEST_DATABASE_URL=postgresql://... pytest -q
Payload shapes mirror real Data API v2 / Gamma responses captured on 2026-12-05.
"""
import json
import time

import pytest

from sbmodel import catalogue, config, dashboard, db, picks, scoring, sync, validate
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


def fill(w, cid, tok, side, price, size, ts, tx, slug=None):
    row = {"type": "TRADE", "proxy_wallet": w, "condition_id": cid, "token_id": tok, "side": side, "price": price,
           "size": size, "usdc_size": round(price * size, 6), "timestamp": ts, "transaction_hash": tx}
    if slug:
        row["event_slug"] = slug
    return row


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

HEAVY_POSITIONS = {}  # wallet -> positions listed by the positions endpoint (heavy wallets)

PRICES = {  # token -> [(ts, price)]
    "t1a": [(T1 - 7300, 0.50), (T1 - 6600, 0.52), (T1 - 2400, 0.53), (T1 - 60, 0.55), (T1 + 600, 0.80)],
    "t1b": [(T1 - 7300, 0.50), (T1 - 600, 0.47), (T1 - 60, 0.45)],
    "t2a": [(T2 - 6000, 0.40), (T2 - 4400, 0.41), (T2 - 60, 0.38)],
}


class FakeClient:
    calls = 0

    def activity(self, wallet, start, max_rows):
        return iter([r for r in ACTIVITY.get(wallet, []) if r["timestamp"] >= start][:max_rows])

    def positions_since(self, wallet, status, start, max_rows):
        if status != "CLOSED":
            return iter([])
        return iter([p for p in HEAVY_POSITIONS.get(wallet, []) if p["last_event_at"] >= start][:max_rows])

    def activity_in(self, wallet, ids, start):
        assert len(ids) <= 20
        return iter([r for r in ACTIVITY.get(wallet, []) if r["condition_id"] in ids and r["timestamp"] >= start])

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


def test_parse_market_real_shapes():
    m = parse_market(MARKETS["0xm1"], {"nba"})
    assert m["is_game"] and m["sport"] == "nba" and m["closed"] and m["payouts"] == [1.0, 0.0]
    assert m["token_ids"] == ["t1a", "t1b"] and m["fee_rate"] == 0.05
    assert parse_ts("2026-12-06 00:00:00+00").isoformat() == "2026-12-06T00:00:00+00:00"
    assert not parse_market(MARKETS["0xm3"], {"nba"})["is_game"]
    unresolved = dict(MARKETS["0xm2"], outcomePrices='["0.62","0.38"]')
    assert not parse_market(unresolved, set())["closed"]


def test_a_game_in_play_is_not_kept_as_coming(conn):
    """Polymarket says one of tomorrow's games began two hours ago: we get its real start. The other was put back an hour: ours
    stays until it has passed."""
    late = gm("0xm5", "Kings vs. Flames", "nhl-la-cgy-x", iso(T4), ["t5a", "t5b"], ["Kings", "Flames"])
    catalogue.store_markets(conn, [parse_market(m, {"nhl"}) for m in (MARKETS["0xm4"], late)])
    conn.commit()
    now = {"0xm4": dict(MARKETS["0xm4"], gameStartTime=iso(NOW - 7200)), "0xm5": dict(late, gameStartTime=iso(T4 + 3600))}

    class Client(FakeClient):
        def gamma_markets(self, ids):
            return [now[c] for c in ids if c in now]
    assert catalogue.refresh_started(conn, Client()) == 1
    starts = {r["condition_id"]: int(r["game_start"].timestamp()) for r in conn.execute("SELECT condition_id, game_start FROM markets")}
    assert starts == {"0xm4": NOW - 7200, "0xm5": T4}
    assert catalogue.refresh_started(conn, Client()) == 0


def test_price_at():
    pts = [(100, 0.4), (200, 0.5)]
    assert picks.price_at(pts, 150) == 0.4
    assert picks.price_at(pts, 200) == 0.5
    assert picks.price_at(pts, 50) == 0.4      # within 15 min before first point
    assert picks.price_at(pts, -2000) is None


def test_price_bucket_follows_what_polymarket_keeps():
    now = 10_000_000_000
    assert picks._bucket(86400, now - 3 * 86400, now) == 60          # a short window this week: 1 minute
    assert picks._bucket(5 * 86400, now - 6 * 86400, now) == 300     # long windows are 5 minutes anyway
    assert picks._bucket(86400, now - 20 * 86400, now) == 300        # 1-minute prices are gone after ~7 days
    assert picks._bucket(86400, now - 70 * 86400, now) == 1800       # and 5-minute ones after ~60


class PolymarketAsItAnswers:
    """Price history as Polymarket answers it: a point each bucket from the window's start, the price as of then,
    except that the window's last bucket, and a point it adds 4 seconds before the window's end, carry the latest
    price whenever the read is made (here the game's result, 1.0)."""
    latest = 1.0

    @staticmethod
    def price(t):
        return round(0.30 + (t // 60) % 40 / 100, 2)

    def price_history(self, token_id, start, end, bucket):
        last = end // bucket * bucket
        pts = [{"timestamp": t, "price": self.latest if t == last else self.price(t)}
               for t in range(-(-start // bucket) * bucket, end + 1, bucket)]
        return pts + [{"timestamp": end - 4, "price": self.latest}]


@pytest.mark.parametrize("age_days, bucket", [(1, 60), (20, 300), (70, 1800)])
@pytest.mark.parametrize("offset", [0, 900, 1496])  # a start on the half-hour, 15 minutes past it, and 24m56s
def test_close_is_read_from_whole_buckets(age_days, bucket, offset):
    pm = PolymarketAsItAnswers()
    gs = 1_800_000_000 + offset                     # 1,800,000,000 is on the half-hour grid
    # Before Dec 15: a window that ended at the start. The point the start's bucket or the added point left before
    # it carried the result as the close.
    old = sorted((p["timestamp"], p["price"]) for p in pm.price_history("x", gs - 6 * 3600, gs + 1, bucket))
    assert picks.price_at(old, gs - 1) == pm.latest
    # Now: a bucket past the start, whole buckets only. The close is the price as of the last bucket before it.
    end, b, pts = picks.read_history(pm, "x", gs - 6 * 3600, gs, now=gs + age_days * 86400)
    assert b == bucket and end == gs + bucket and all(t + b < end for t, _ in pts)
    assert picks.price_at(pts, gs - 1) == pm.price((gs - 1) // bucket * bucket) != pm.latest
    # Read 30 seconds after the start (the window can't run past now): still a price from before it.
    end, b, pts = picks.read_history(pm, "x", gs - 6 * 3600, gs, now=gs + 30)
    assert b == 60 and end == gs + 29
    assert picks.price_at(pts, gs - 1) in {pm.price(gs - 1 - k) for k in range(120)} - {pm.latest}


def test_closes_read_before_the_fix_are_read_again(conn):
    client = FakeClient()
    for w in (A, B):
        conn.execute("INSERT INTO sources (wallet) VALUES (%s)", (w,))
    conn.commit()
    sync.sync_all(conn, client)
    assert picks.fetch_prices(conn, client) == 3
    assert {r["reading"] for r in conn.execute("SELECT reading FROM price_fetches")} == {picks.READING}
    assert picks.tokens_needing_prices(conn) == []
    # As fetches from before the fix left them: no reading. Starts on the minute, read 9 hours after: kept.
    conn.execute("UPDATE markets SET game_start = date_trunc('minute', game_start)")
    conn.execute("""UPDATE price_fetches pf SET reading = NULL, bucket = 60, fetched_at = m.game_start + interval '9 hours'
                    FROM tokens t JOIN markets m ON m.condition_id = t.condition_id WHERE t.id = pf.token""")
    conn.commit()
    assert picks.tokens_needing_prices(conn) == []
    # A close at the result, or a read within 8 hours of the start (the price in play), is read again.
    tok = {r["token_id"]: r["id"] for r in conn.execute("SELECT id, token_id FROM tokens")}
    conn.execute("UPDATE price_fetches SET close_price = 0.999 WHERE token = %s", (tok["t1a"],))
    conn.execute("""UPDATE price_fetches pf SET fetched_at = m.game_start + interval '1 hour'
                    FROM tokens t JOIN markets m ON m.condition_id = t.condition_id
                    WHERE t.id = pf.token AND pf.token = %s""", (tok["t1b"],))
    conn.commit()
    assert {r["token"] for r in picks.tokens_needing_prices(conn)} == {tok["t1a"], tok["t1b"]}
    assert picks.fetch_prices(conn, client) == 2
    rows = {r["token"]: r for r in conn.execute("SELECT * FROM price_fetches")}
    assert rows[tok["t1a"]]["reading"] == rows[tok["t1b"]]["reading"] == picks.READING
    assert rows[tok["t1a"]]["close_price"] == pytest.approx(0.55)
    # Read the new way, a close at the result is the result: not read again.
    conn.execute("UPDATE price_fetches SET close_price = 1.0 WHERE token = %s", (tok["t1a"],))
    conn.commit()
    assert picks.tokens_needing_prices(conn) == []


def test_big_bettors_are_tails_from_five_bets():
    big = [20_000.0] * 6
    # 6 bets of $20k, CLV +0.3 ± 1 (inside the luck range), 4 won: a tail by the big-bettor rule.
    t = scoring.score_wallet(_scored(6, 0.3, 0.5, 4, big), 0, 0, False)
    assert t["role"] == "tail" and "big_bettor" in t["flags"] and t["eligible"]
    assert t["lag_clv"] == pytest.approx(0.3) and t["lag_clv"] < scoring.LUCK_Z * t["lag_clv_se"]
    assert 0 < t["rating"] < 0.3        # a 6-bet record barely moves the card
    # The same with $5k bets, or 4 bets, isn't judged yet.
    assert scoring.score_wallet(_scored(6, 0.3, 0.5, 4, [5_000.0] * 6), 0, 0, False)["role"] == "thin"
    assert scoring.score_wallet(_scored(4, 0.3, 0.5, 3, big[:4]), 0, 0, False)["role"] == "thin"
    # Big bets below the close: thin, not a fade.
    f = scoring.score_wallet(_scored(6, -0.3, -0.5, 1, big), 0, 0, False)
    assert f["role"] == "thin" and "big_bettor" in f["flags"]
    # Above the close but down money: a hold if a proven lifetime winner, otherwise thin.
    assert scoring.score_wallet(_scored(6, 0.3, 0.5, 2, big), 0, 0, False)["role"] == "thin"
    assert scoring.score_wallet(_scored(6, 0.3, 0.5, 2, big), 0, 0, False,
                                lifetime=(1_000_000, 5_000_000))["role"] == "light_tail"
    # From 50 bets a big bettor is judged like any other: CLV +0.2 ± 1 over 60 bets is inside the luck range.
    n = scoring.score_wallet(_scored(60, 0.2, 0.5, 40, [20_000.0] * 60), 0, 0, False)
    assert n["role"] == "neutral" and "big_bettor" not in n["flags"]


def test_consistent_winners_are_holds():
    # 120 bets at 50c, 85 won (71%), up $5,000, CLV +0.1 ± 1 (inside the luck range): a hold, flagged.
    w = scoring.score_wallet(_scored(120, 0.1, 0.0, 85), 0, 0, False)
    assert w["role"] == "light_tail" and "consistent_winner" in w["flags"] and w["rating"] > 0 and w["eligible"]
    # 67% won, or only 90 bets: neutral.
    assert scoring.score_wallet(_scored(120, 0.1, 0.0, 80), 0, 0, False)["role"] == "neutral"
    assert scoring.score_wallet(_scored(90, 0.1, 0.0, 70), 0, 0, False)["role"] == "neutral"
    # 79% won, up $6,700 (5.6%), but on favourites at 75c: what the price says, not a winner.
    fav = scoring.score_wallet(_scored(120, 0.1, 0.0, 95, [1000.0] * 120, price=0.75), 0, 0, False)
    assert fav["roi"] > 0.05 and fav["pnl"] > 1000 and fav["role"] == "neutral"
    # Clearly below the closing line: winning by luck, or not on bets we could copy. Neutral.
    assert scoring.score_wallet(_scored(120, -0.5, 0.0, 85), 0, 0, False)["role"] == "neutral"
    # A winner the closing line backs is a tail, by the tail rule.
    t = scoring.score_wallet(_scored(120, 1.0, 0.5, 85), 0, 0, False)
    assert t["role"] == "tail" and "consistent_winner" not in t["flags"]


def test_empty_price_fetches_are_retried_with_a_coarser_bucket(conn):
    client = FakeClient()
    for w in (A, B):
        conn.execute("INSERT INTO sources (wallet) VALUES (%s)", (w,))
    conn.commit()
    sync.sync_all(conn, client)
    assert picks.fetch_prices(conn, client) == 3
    assert picks.tokens_needing_prices(conn) == []
    # As the backfill left them: no points, no bucket recorded (it asked for 1 minute on a 20-day-old game).
    conn.execute("UPDATE price_fetches SET n_points = 0, close_price = NULL, bucket = NULL,"
                 " window_start = extract(epoch FROM now())::bigint - 20 * 86400")
    conn.commit()
    assert len(picks.tokens_needing_prices(conn)) == 3
    asked = []
    real = client.price_history
    client.price_history = lambda tok, start, end, bucket: asked.append(bucket) or real(tok, start, end, bucket)
    assert picks.fetch_prices(conn, client) == 3
    assert set(asked) == {60}  # the windows themselves are recent in this test: 1 minute is still kept for them
    assert all(r["bucket"] == 60 for r in conn.execute("SELECT bucket FROM price_fetches"))
    # A fetch that comes back empty with the bucket it needs isn't asked again.
    conn.execute("UPDATE price_fetches SET n_points = 0, close_price = NULL")
    conn.commit()
    assert picks.tokens_needing_prices(conn) == []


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
    from sbmodel import sheets
    table = sheets.rows(conn)
    assert table[0] == sheets.HEADER and len(table) == 3 and all(len(r) == len(sheets.HEADER) for r in table)
    assert {r[4] for r in table[1:]} == {"nhl 2, nba 1", "nba 1"}  # A also holds the open Jets game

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

    # The dashboard: A as a tail, holding the Jets for tomorrow's game. The page reads snapshots, so this
    # shows only once they are taken again.
    conn.execute("UPDATE scores SET role = 'tail' WHERE wallet = %s", (A,))
    conn.execute("UPDATE sources SET name = 'alpha' WHERE wallet = %s", (A,))
    assert conn.execute("SELECT count(*) AS n FROM dash.today_sides").fetchone()["n"] == 0
    snap = dashboard.refresh(conn)
    assert snap["positions"] == 1 and snap["leaderboard"] >= 1, snap
    lb = conn.execute("SELECT * FROM dash.leaderboard").fetchall()
    assert [r["wallet"] for r in lb if r["role"] == "tail"] == [A]
    ra = next(r for r in lb if r["wallet"] == A)
    assert ra["role_rank"] == 1 and ra["sports"] == "nhl 2, nba 1" and ra["name"] == "alpha"
    assert isinstance(ra["pnl"], float) and ra["settled"] == 2
    sides = conn.execute("SELECT * FROM dash.today_sides").fetchall()
    assert len(sides) == 1, sides
    pos = conn.execute("SELECT p.rating, p.sport, s.by_sport FROM dash.positions_snap p"
                       " JOIN scores s ON s.wallet = p.wallet").fetchone()
    assert pos["rating"] == round(pos["by_sport"][pos["sport"]]["rating"], 2)  # its rating in that sport
    s = sides[0]
    assert s["outcome"] == "Jets" and s["tails"] == 1 and s["tail_stake"] == 45 and s["tail_names"] == "alpha"
    assert s["fades"] == 0 and s["avg_price"] == 0.45
    st = conn.execute("SELECT * FROM dash.status").fetchone()
    assert st["tails"] == 1 and st["wallets"] == 3 and st["db_mb"] > 0 and st["last_sync_at"] is not None
    assert st["snapshot_at"] is not None
    # A game that has started leaves the page without a new snapshot.
    conn.execute("UPDATE dash.positions_snap SET game_start_ts = now() - interval '1 minute'")
    assert conn.execute("SELECT count(*) AS n FROM dash.today_sides").fetchone()["n"] == 0
    conn.rollback()


def test_flags():
    base = {"condition_id": "c", "settled": True, "buy_usdc": 10, "pnl": 0.1, "payout": 1, "raw_clv": 0,
            "lag_clv": 0, "sport": "nba", "buy_shares": 20, "sell_shares": 0, "lag_price": None,
            "market_type": "moneyline"}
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
            "buy_shares": 20, "sell_shares": 0, "avg_price": 0.5, "lag_price": 0.5, "market_type": "spreads"}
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


    # Player props and other thin markets don't count; a tail must clear 1.96 standard errors.
    props = [dict(base, condition_id=f"p{i}", market_type="points", lag_clv=30) for i in range(10)]
    s = scoring.score_wallet(good + props, 20, 0, False)
    assert s["n_clv"] == 10 and s["lag_clv"] == 1
    noisy = [dict(base, condition_id=f"n{i}", lag_clv=(4 if i % 2 else -2)) for i in range(60)]
    s = scoring.score_wallet(noisy, 60, 0, False)       # mean 1, SE ~0.39: clears 1.96 SE
    assert s["role"] == "tail"
    noisy = [dict(base, condition_id=f"n{i}", lag_clv=(10 if i % 2 else -8)) for i in range(60)]
    s = scoring.score_wallet(noisy, 60, 0, False)       # mean 1, SE ~1.17: inside the luck range
    assert s["role"] == "neutral"


def _heavy_feed(w, start=T1 - 9000):
    """Four trades on a crypto market, then one on the NBA game."""
    rows = [fill(w, "0xm3", "t3a", "BUY", 0.5, 10, start + i, f"{w}c{i}", slug="btc-up-or-down") for i in range(4)]
    rows.append(fill(w, "0xm1", "t1a", "BUY", 0.50, 100, T1 - 7200, f"{w}g0", slug="nba-sas-dal-2026-12-07"))
    return rows


def test_heavy_wallet_read_through_its_feed(conn, monkeypatch):
    from sbmodel import config
    monkeypatch.setattr(config, "MAX_FILLS_PER_WALLET_RUN", 3)
    client = FakeClient()
    H = "0xeeee"
    ACTIVITY[H] = _heavy_feed(H)
    conn.execute("INSERT INTO sources (wallet) VALUES (%s)", (H,))
    conn.commit()
    stats = sync.sync_all(conn, client)
    assert stats["heavy"] == 1 and stats["capped"] == 0
    src = conn.execute("SELECT * FROM sources WHERE wallet = %s", (H,)).fetchone()
    assert src["heavy"] and src["active"] and not src["sync_capped"] and src["last_synced_ts"] == T1 - 7200
    ps = picks_of(conn, H)
    assert len(ps) == 1 and ps[0]["token_id"] == "t1a" and ps[0]["buy_shares"] == 100

    # A quiet day later: read normally, nothing counted twice, still marked heavy.
    ACTIVITY[H].append(fill(H, "0xm1", "t1a", "BUY", 0.60, 50, T1 - 3000, "Hg1", slug="nba-sas-dal-2026-12-07"))
    stats = sync.sync_all(conn, client)
    p = picks_of(conn, H)[0]
    assert p["buy_shares"] == 150 and p["n_fills"] == 2 and stats["heavy"] == 0
    assert conn.execute("SELECT heavy FROM sources WHERE wallet = %s", (H,)).fetchone()["heavy"]
    del ACTIVITY[H]


def test_heavy_wallet_with_a_long_feed_read_through_positions(conn, monkeypatch):
    from sbmodel import config
    monkeypatch.setattr(config, "MAX_FILLS_PER_WALLET_RUN", 3)
    monkeypatch.setattr(config, "HEAVY_MAX_STREAM", 3)  # the feed would be too long to read
    client = FakeClient()
    P = "0xffff"
    ACTIVITY[P] = _heavy_feed(P)
    HEAVY_POSITIONS[P] = [
        {"condition_id": "0xm1", "event_slug": "nba-sas-dal-2026-12-07", "last_event_at": T1 - 7200},
        {"condition_id": "0xm3", "event_slug": "btc-up-or-down", "last_event_at": T1 - 8996},
    ]
    conn.execute("INSERT INTO sources (wallet) VALUES (%s)", (P,))
    conn.commit()
    stats = sync.sync_all(conn, client)
    assert stats["heavy"] == 1 and stats["capped"] == 0
    src = conn.execute("SELECT * FROM sources WHERE wallet = %s", (P,)).fetchone()
    assert src["heavy"] and src["active"] and src["last_synced_ts"] == T1 - 7200
    ps = picks_of(conn, P)
    assert len(ps) == 1 and ps[0]["token_id"] == "t1a" and ps[0]["buy_shares"] == 100

    # Too many positions even so: a bot, dropped, and nothing counted twice.
    monkeypatch.setattr(config, "HEAVY_MAX_POSITIONS", 1)
    ACTIVITY[P] += [fill(P, "0xm3", "t3a", "BUY", 0.5, 10, T1 - 7000 + i, f"Pc{i}", slug="btc-up-or-down")
                    for i in range(3)]
    HEAVY_POSITIONS[P][1]["last_event_at"] = T1 - 6998
    stats = sync.sync_all(conn, client)
    src = conn.execute("SELECT * FROM sources WHERE wallet = %s", (P,)).fetchone()
    assert stats["capped"] == 1 and src["sync_capped"] and not src["active"]
    assert picks_of(conn, P)[0]["buy_shares"] == 100
    del ACTIVITY[P], HEAVY_POSITIONS[P]


def test_two_wallets_on_a_new_market_at_once(conn):
    """Whichever worker looks the market up, both wallets' fills count."""
    client = FakeClient()
    ws = [f"0x{i:04x}" for i in range(12)]
    for i, w in enumerate(ws):
        ACTIVITY[w] = [fill(w, "0xm2", "t2a", "BUY", 0.40, 20 + i, T2 - 5000, f"{w}t")]  # $8+ each
        conn.execute("INSERT INTO sources (wallet) VALUES (%s)", (w,))
    conn.commit()
    sync.sync_all(conn, client)
    total = conn.execute("SELECT sum(buy_shares) AS s, count(*) AS n FROM picks").fetchone()
    assert total["n"] == 12 and total["s"] == sum(20 + i for i in range(12))
    for w in ws:
        del ACTIVITY[w]


def test_wallets_dropped_as_bots_come_back_heavy(conn):
    conn.execute("INSERT INTO sources (wallet, sync_capped, active) VALUES ('0x1', true, false), ('0x2', false, true)")
    conn.execute("DROP SCHEMA dash CASCADE")  # an older database has no dashboard views
    conn.execute("ALTER TABLE sources DROP COLUMN heavy")
    conn.commit()
    db.init_schema(conn)
    rows = {r["wallet"]: r for r in conn.execute("SELECT * FROM sources")}
    assert rows["0x1"]["heavy"] and rows["0x1"]["active"] and not rows["0x1"]["sync_capped"]
    assert not rows["0x2"]["heavy"] and rows["0x2"]["active"]
    db.init_schema(conn)  # runs once: a wallet capped later in heavy mode stays dropped
    conn.execute("UPDATE sources SET sync_capped = true, active = false WHERE wallet = '0x1'")
    conn.commit()
    db.init_schema(conn)
    assert not conn.execute("SELECT active FROM sources WHERE wallet = '0x1'").fetchone()["active"]


def test_prune_keeps_only_picked_sides_and_totals(conn):
    client = FakeClient()
    W = "0x9999"
    prop = gm("0xm5", "Points O/U", "nba-sas-dal-x", iso(T1), ["t5a", "t5b"], ["Over", "Under"], closed=True,
              prices=("1", "0"), smt="points")
    MARKETS["0xm5"] = prop
    ACTIVITY[W] = [fill(W, "0xm5", "t5a", "BUY", 0.5, 100, T1 - 5000, "p1"),      # a prop: never stored
                   fill(W, "0xm2", "t2b", "BUY", 0.5, 4, T2 - 5000, "p2"),        # $2 on a market nobody picked
                   fill(W, "0xm1", "t1a", "BUY", 0.5, 100, T1 - 5000, "p3")]      # a real pick
    conn.execute("INSERT INTO sources (wallet) VALUES (%s)", (W,))
    conn.commit()
    sync.sync_all(conn, client)
    markets = {r["condition_id"] for r in conn.execute("SELECT condition_id FROM markets")}
    assert markets == {"0xm1"} and len(picks_of(conn, W)) == 1

    # Rows stored under the old rules are pruned, and the space compacted.
    from sbmodel import prune
    conn.execute("""INSERT INTO markets (condition_id, is_game, market_type, game_start) VALUES
                    ('0xm5', true, 'points', now()), ('0xm2', true, 'moneyline', now())""")
    conn.execute("""INSERT INTO tokens (token_id, condition_id, outcome_index) VALUES
                    ('t5a', '0xm5', 0), ('t2b', '0xm2', 1)""")
    tid = conn.execute("SELECT id FROM tokens WHERE token_id = 't5a'").fetchone()["id"]
    wid = conn.execute("SELECT id FROM sources WHERE wallet = %s", (W,)).fetchone()["id"]
    conn.execute("""INSERT INTO picks (wallet_id, token, first_at, last_at, buy_shares, buy_usdc, avg_price)
                    VALUES (%s, %s, 1, 1, 10, 5, 0.5)""", (wid, tid))
    conn.execute("INSERT INTO price_fetches (token, window_start, window_end, n_points) VALUES (%s, 0, 1, 1)", (tid,))
    conn.commit()
    out = prune.prune(conn)
    assert out == {"picks": 1, "price_fetches": 1, "tokens": 2, "markets": 2}
    assert {r["condition_id"] for r in conn.execute("SELECT condition_id FROM markets")} == {"0xm1"}
    assert prune.compact(conn, tables=("picks", "tokens")) > 0
    assert len(picks_of(conn, W)) == 1
    del ACTIVITY[W], MARKETS["0xm5"]


def test_sheet_values_keep_tails_fades_and_the_best_neutral_as_text():
    from sbmodel import sheets
    def row(wallet, name, role, flags=""):
        r = [None] * len(sheets.HEADER)
        r[0], r[1], r[3], r[4], r[18] = wallet, name, role, "nba 3", flags
        r[19] = f"https://polymarket.com/profile/{wallet}"
        return r
    table = [sheets.HEADER, row("0x1", "-ace", "tail"), row("0x2", None, "fade", "heavy"),
             row("0x3", "=sum", "neutral"), row("0x4", "n4", "neutral"), row("0x5", "n5", "neutral"),
             row("0x6", "thin one", "thin")]
    out = sheets.sheet_values(table, neutral=2)
    assert [r[0] for r in out[1:]] == ["0x1", "0x2", "0x3", "0x4"]
    assert out[1][1] == "'-ace" and out[2][1] == "" and out[3][1] == "'=sum" and out[2][18] == "'heavy"
    assert out[1][4] == "'nba 3" and out[1][2] == "" and out[1][3] == "tail"
    assert out[4][19] == '=HYPERLINK("https://polymarket.com/profile/"&A5,"profile")'
    assert all(len(r) == len(sheets.HEADER) for r in out)


def _card_positions(conn, rows):
    cols = ["game_start_ts", "game_start", "sport", "event_title", "question", "market_type", "line", "outcome",
            "token_id", "condition_id", "wallet", "name", "role", "rating", "stake", "avg_price", "last_buy_at",
            "median_stake", "role_rank", "fee_rate"]
    for r in rows:
        base = {"game_start_ts": None, "game_start": "2030-01-01T00:00:00Z", "sport": "nhl", "line": None,
                "market_type": "moneyline", "last_buy_at": None, "fee_rate": 0.05}
        base.update(r)
        conn.execute(f"INSERT INTO dash.positions_snap ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})",
                     [base[c] for c in cols])


def test_best_bets_follow_the_plan(conn):
    import math
    # The plan counted a fade at half weight; the live weight is 0 (the backtest's ask 4.5), checked at the end.
    conn.execute("UPDATE model_params SET value = 0.5 WHERE key = 'fade_weight'")
    soon = conn.execute("SELECT now() + interval '10 hours' AS t").fetchone()["t"]
    game = {"game_start_ts": soon, "event_title": "Kings vs. Jets", "question": "Kings vs. Jets", "condition_id": "m"}
    other = {"game_start_ts": soon, "event_title": "Bruins vs. Leafs", "question": "Bruins vs. Leafs",
             "condition_id": "n"}
    thin = {"game_start_ts": soon, "event_title": "Ducks vs. Kraken", "question": "Ducks vs. Kraken: O/U 6.5",
            "condition_id": "z"}
    quiet = {"game_start_ts": soon, "event_title": "Ducks vs. Kraken", "question": "Ducks vs. Kraken: O/U 7.5",
             "condition_id": "q"}
    _card_positions(conn, [
        # Jets: a tail at twice its usual stake, price unmoved since it bought.
        dict(game, outcome="Jets", token_id="tA", wallet="w1", name="one", role="tail", rating=2.0, stake=200,
             median_stake=100, avg_price=0.50, role_rank=40),
        # A tail whose edge the price has already used up (bought at 0.49, now 0.50).
        dict(game, outcome="Jets", token_id="tA", wallet="w2", name="two", role="tail", rating=1.0, stake=100,
             median_stake=100, avg_price=0.49, role_rank=41),
        # A tail at half its usual stake; the price fell since (that doesn't add to its edge).
        dict(game, outcome="Jets", token_id="tA", wallet="w3", name="three", role="tail", rating=1.0, stake=50,
             median_stake=100, avg_price=0.52, role_rank=42),
        # A fade on the Kings: half weight, for the Jets.
        dict(game, outcome="Kings", token_id="tB", wallet="w4", name="four", role="fade", rating=-1.0, stake=100,
             median_stake=100, avg_price=0.50, role_rank=3),
        # Second game: a big tail on the Bruins, but a top-20 tail on the Leafs.
        dict(other, outcome="Bruins", token_id="nA", wallet="w5", name="five", role="tail", rating=3.0,
             stake=900, median_stake=100, avg_price=0.50, role_rank=30),
        dict(other, outcome="Leafs", token_id="nB", wallet="w6", name="six", role="tail", rating=1.0, stake=100,
             median_stake=100, avg_price=0.50, role_rank=5),
        # Third game: the same big tail, but on a line nobody trades (bid 3 cents, ask 97), and a fourth whose
        # quotes look fine but nothing traded in the last 24 hours.
        dict(thin, outcome="Over", token_id="zA", wallet="w5", name="five", role="tail", rating=3.0,
             stake=900, median_stake=100, avg_price=0.50, role_rank=30),
        dict(quiet, outcome="Over", token_id="qA", wallet="w5", name="five", role="tail", rating=3.0,
             stake=900, median_stake=100, avg_price=0.50, role_rank=30),
    ])
    for token, cond, outcome, bid, ask, vol in [
            ("tA", "m", "Jets", 0.50, 0.50, 5000), ("tB", "m", "Kings", 0.50, 0.50, 5000),
            ("nA", "n", "Bruins", 0.50, 0.50, 5000), ("nB", "n", "Leafs", 0.50, 0.50, 5000),
            ("zA", "z", "Over", 0.03, 0.97, 5000), ("zB", "z", "Under", 0.03, 0.97, 5000),
            ("qA", "q", "Over", 0.50, 0.53, None), ("qB", "q", "Under", 0.47, 0.50, None)]:
        conn.execute("INSERT INTO dash.sides_snap (token_id, condition_id, outcome, price, price_at, bid, ask,"
                     " volume_24h, book_at) VALUES (%s, %s, %s, 0.50, now(), %s, %s, %s, now())",
                     (token, cond, outcome, bid, ask, vol))
    # The fill check read the Jets' and the Bruins' books: our whole $100 fills at 0.50.
    conn.execute("UPDATE dash.sides_snap SET fill_price = 0.50, fill_worst = 0.50, fill_usd = 100, fill_at = now()"
                 " WHERE token_id IN ('tA', 'nA')")
    bets = {r["token_id"]: r for r in conn.execute("SELECT * FROM dash.best_bets").fetchall()}
    assert set(bets) == {"tA", "nA", "qA"}, bets  # the other sides have no edge, and the thin line isn't scored
    assert dashboard.is_real_market(0.49, 0.52) and dashboard.is_real_market(0.50, 0.53)
    assert not dashboard.is_real_market(0.03, 0.97) and not dashboard.is_real_market(0.46, 0.53)
    assert not bets["qA"]["eligible"] and not bets["qA"]["fill_ok"]  # an edge, but its book wasn't read

    # Jets: w1 pushes 2 × 2 = 4 points (0.16 in log-odds, capped at 0.15), w2 nothing, w3 1 × 0.5, w4 0.5 × 1;
    # the sum times the push scale (1).
    s = 0.15 + 0.005 / 0.25 + 0.005 / 0.25
    model = 1 / (1 + math.exp(-s))
    cost = 0.5 + 0.05 * 0.25
    edge = 100 * (model - cost)
    points = min(5, edge / 0.75) + 1  # two tails isn't three, the fade on the Kings adds one
    j = bets["tA"]
    assert j["model_pct"] == pytest.approx(100 * model, abs=0.05)
    assert j["edge_pts"] == pytest.approx(edge, abs=0.005)
    assert j["confidence"] == math.floor(10 * points) and j["strength"] == 5
    assert j["tails_for"] == 2 and j["fades_other_side"] == 1 and not j["sharp_against"]
    # The price check: the whole stake fills within 2 cents of the midpoint, and the edge clears 2 points.
    assert j["eligible"] and j["fill_ok"] and j["rule"] == "price check" and j["min_edge_pts"] == 2
    assert j["price"] == 0.5 and j["best_ask"] == 0.5 and j["fill_usd"] == 100
    assert j["shift"] == pytest.approx(s, abs=1e-4)
    target = model - 0.02
    assert j["max_price"] == pytest.approx((1.05 - math.sqrt(1.05 ** 2 - 0.2 * target)) / 0.1, abs=0.001)
    assert j["backed_by"] == "one, four, three" and j["against"] == ""

    # Bruins: capped at 0.15 for, 0.04 against: under 2 points of edge, so no bet (it fills fine).
    b = bets["nA"]
    assert b["sharp_against"] and b["strength"] == 1 and not b["eligible"] and b["against"] == "six"
    expected = 100 * (1 / (1 + math.exp(-(0.15 - 0.04))) - cost)
    assert 0 < expected < 2 and b["fill_ok"] and b["edge_pts"] == pytest.approx(expected, abs=0.005)
    assert b["confidence"] == max(0, math.floor(10 * (expected / 0.75 - 2)))

    # A book too thin for the whole stake, or one that only fills 3 cents up, isn't bet.
    conn.execute("UPDATE dash.sides_snap SET fill_usd = 60 WHERE token_id = 'tA'")
    assert not conn.execute("SELECT eligible FROM dash.best_bets WHERE token_id = 'tA'").fetchone()["eligible"]
    conn.execute("UPDATE dash.sides_snap SET fill_usd = 100, fill_worst = 0.53 WHERE token_id = 'tA'")
    assert not conn.execute("SELECT eligible FROM dash.best_bets WHERE token_id = 'tA'").fetchone()["eligible"]
    conn.execute("UPDATE dash.sides_snap SET fill_worst = 0.50 WHERE token_id = 'tA'")

    # The stake is sized from our chance at the smaller push, kelly_push_scale (0.5, ask 5): the bet rule keeps
    # push_scale (1).
    assert j["s_raw"] == pytest.approx(s, abs=1e-4) and j["push_scale"] == 1 and j["kelly_push_scale"] == 0.5
    p_kelly = 1 / (1 + math.exp(-0.5 * s))
    kelly = (p_kelly - cost) / (1 - cost)
    assert j["p_kelly"] == pytest.approx(p_kelly, abs=1e-4) and j["kelly"] == pytest.approx(kelly, abs=1e-5)
    assert j["best_bid"] == 0.5 and j["fill"] == 0.5 and j["fee_rate"] == 0.05

    # The card sizes it: a quarter Kelly at push 1 would be 1.8% of $10,000, $179, under the 5% cap (Dec 15; the 1%
    # cap before made it $100); at push 0.5 it is 0.58%, $58. The Bruins are a watch.
    conn.execute("UPDATE model_params SET value = 1 WHERE key = 'kelly_push_scale'")
    assert conn.execute("SELECT stake FROM dash.card WHERE token_id = 'tA'").fetchone()["stake"] == 179
    conn.execute("UPDATE model_params SET value = 0.01 WHERE key = 'max_bet_pct'")
    assert conn.execute("SELECT stake FROM dash.card WHERE token_id = 'tA'").fetchone()["stake"] == 100
    conn.execute("UPDATE model_params SET value = 0.05 WHERE key = 'max_bet_pct'")
    conn.execute("UPDATE model_params SET value = 0.5 WHERE key = 'kelly_push_scale'")
    card = {r["token_id"]: r for r in conn.execute("SELECT * FROM dash.card").fetchall()}
    stake = round(10000 * 0.25 * round(kelly, 5))
    assert stake == 58
    assert card["tA"]["stake"] == stake and card["tA"]["status"] == "bet" and card["tA"]["mode"] == "paper"
    assert card["nA"]["stake"] == 0 and card["nA"]["status"] == "watch"
    assert card["tA"]["market_pct"] == 50 and card["tA"]["model_pct"] == j["model_pct"]

    # All three go into the paper log once: the Jets as a bet, the Bruins and the quiet line as watches.
    from sbmodel import grading
    assert grading.log_picks(conn) == {"new": 3, "new_picks": 1, "upgraded": 0}
    assert grading.log_picks(conn) == {"new": 0, "new_picks": 0, "upgraded": 0}
    logged = {r["token_id"]: r for r in conn.execute("SELECT * FROM paper_picks").fetchall()}
    assert logged["tA"]["is_pick"] and logged["tA"]["stake"] == stake and logged["tA"]["mode"] == "paper"
    assert not logged["nA"]["is_pick"] and logged["nA"]["stake"] == 0
    assert [d["name"] for d in logged["tA"]["drivers"]] == ["one", "three", "two", "four"]
    assert [d["side"] for d in logged["tA"]["drivers"]] == ["for", "for", "for", "against"]
    again = {r["token_id"]: r for r in conn.execute("SELECT * FROM dash.card").fetchall()}
    assert again["tA"]["status"] == "bet logged" and again["tA"]["stake"] == stake

    # The shadow log takes every side with an edge at every run, bet or not, with the taker's price and the bid.
    assert grading.log_shadow(conn) == 3
    shadow = {r["token_id"]: r for r in conn.execute("SELECT * FROM card_shadow").fetchall()}
    assert set(shadow) == {"tA", "nA", "qA"}
    t = shadow["tA"]
    assert t["eligible"] and t["fill_ok"] and t["bid"] == 0.5 and t["ask"] == 0.5 and t["fill"] == 0.5
    assert t["cost"] == pytest.approx(cost, abs=1e-4) and t["edge_pts"] == j["edge_pts"]
    assert t["p_model"] == pytest.approx(model, abs=1e-4) and t["p_kelly"] == pytest.approx(p_kelly, abs=1e-4)
    assert t["s_raw"] == pytest.approx(s, abs=1e-4) and t["push_scale"] == 1 and t["kelly_push_scale"] == 0.5
    assert t["min_edge_pts"] == 2 and t["tails_for"] == 2 and t["condition_id"] == "m" and t["sport"] == "nhl"
    assert t["game_start"] == soon and t["close_price"] is None and t["graded_at"] is None
    assert not shadow["nA"]["eligible"] and shadow["nA"]["fill_ok"] and 0 < shadow["nA"]["edge_pts"] < 2
    assert shadow["qA"]["fill"] == 0.53 and shadow["qA"]["bid"] == 0.50 and not shadow["qA"]["fill_ok"]
    # A later run logs them again; a side whose game has started isn't logged.
    conn.execute("UPDATE dash.positions_snap SET game_start_ts = now() - interval '1 minute'"
                 " WHERE condition_id = 'n'")
    conn.commit()
    assert grading.log_shadow(conn) == 2
    assert conn.execute("SELECT count(*) AS n FROM card_shadow").fetchone()["n"] == 5

    # With fades at the live weight, 0, the fade on the Kings no longer pushes the Jets, but it still holds the
    # other side (counted at full weight: the confidence points and the fade veto read it).
    conn.execute("UPDATE model_params SET value = 0 WHERE key = 'fade_weight'")
    j0 = conn.execute("SELECT * FROM dash.best_bets WHERE token_id = 'tA'").fetchone()
    assert j0["shift"] == pytest.approx(0.15 + 0.005 / 0.25, abs=1e-4)
    assert j0["backed_by"] == "one, three" and j0["fades_other_side"] == 1 and j0["eligible"]
    assert j0["fade_s"] > 0 and not j0["fades_hold"]


def test_books_mirror_the_second_outcome():
    class Gamma:
        def __init__(self):
            self.calls = []

        def gamma(self, path, params):
            self.calls.append(params)
            return [
                {"clobTokenIds": '["a1", "a2"]', "bestBid": 0.44, "bestAsk": "0.46", "liquidityNum": 5000,
                 "volume24hr": 1200, "acceptingOrders": True},
                {"clobTokenIds": ["b1", "b2"], "bestBid": None, "bestAsk": 0.5},  # no bid: no book
                {"clobTokenIds": '["c1", "c2"]', "bestBid": 0.4, "bestAsk": 0.41, "acceptingOrders": False},
            ]

    g = Gamma()
    out = dashboard.books(g, [f"0x{i}" for i in range(45)])
    assert len(g.calls) == 2  # 40 condition ids a call
    assert out["a1"] == (0.44, 0.46, 5000.0, 1200.0)
    assert out["a2"] == (0.54, 0.56, 5000.0, 1200.0)
    assert set(out) == {"a1", "a2"}


def test_fill_walks_the_asks_best_first():
    # $100: 100 shares at 0.51 ($51), 50 at 0.52 ($26), then the last $23 at 0.53.
    asks = [{"price": "0.53", "size": "100"}, {"price": "0.51", "size": "100"}, {"price": "0.52", "size": "50"}]
    avg, worst, usd = dashboard.fill(asks, 100)
    assert worst == 0.53 and usd == pytest.approx(100)
    assert avg == pytest.approx(100 / (100 + 50 + 23 / 0.53))
    # A book too thin for the stake gives what it has.
    assert dashboard.fill([{"price": "0.50", "size": "40"}], 100) == (0.5, 0.5, pytest.approx(20))
    assert dashboard.fill([{"price": "1", "size": "40"}, {"price": "x"}], 100) == (None, None, 0.0)


def test_fill_check_reads_the_books_of_sides_with_an_edge(conn):
    soon = conn.execute("SELECT now() + interval '10 hours' AS t").fetchone()["t"]
    game = {"game_start_ts": soon, "event_title": "Stars vs. Wild", "question": "Stars vs. Wild", "condition_id": "l"}
    # Two full tails at three times their stake: 0.30 in log-odds.
    _card_positions(conn, [
        dict(game, outcome="Stars", token_id="lA", wallet=f"w{i}", name=f"tail{i}", role="tail", rating=3.0,
             stake=300, median_stake=100, avg_price=0.50, role_rank=i) for i in (1, 2)])
    for token, outcome in (("lA", "Stars"), ("lB", "Wild")):
        conn.execute("INSERT INTO dash.sides_snap (token_id, condition_id, outcome, price, price_at, bid, ask,"
                     " volume_24h, book_at) VALUES (%s, 'l', %s, 0.50, now(), 0.49, 0.50, 5000, now())",
                     (token, outcome))
    conn.commit()
    before = conn.execute("SELECT * FROM dash.best_bets").fetchall()
    assert [r["token_id"] for r in before] == ["lA"] and not before[0]["eligible"]  # no book read yet

    class Books:
        def __init__(self, asks):
            self.asks, self.asked = asks, []

        def book(self, token_id):
            self.asked.append(token_id)
            if self.asks is None:
                raise RuntimeError("404 No orderbook exists")
            return {"bids": [], "asks": self.asks}

    # 150 shares at 0.50 ($75), the rest at 0.51: within 2 cents of the 0.495 midpoint.
    books = Books([{"price": "0.51", "size": "1000"}, {"price": "0.50", "size": "150"}])
    out = dashboard.fill_check(conn, books)
    assert books.asked == ["lA"] and out == {"checked": 1, "read": 1, "stake": 100.0, "full_stake_fills": 1}
    r = conn.execute("SELECT * FROM dash.best_bets").fetchone()
    avg = 100 / (150 + 25 / 0.51)
    assert r["price"] == pytest.approx(avg, abs=0.0005) and r["best_ask"] == 0.5 and r["fill_ok"]
    assert r["cost"] == pytest.approx(avg + 0.05 * avg * (1 - avg), abs=1e-4)
    assert r["eligible"] and r["edge_pts"] >= 2

    # Only 1,000 shares at 0.52 behind the first $75: 2.5 cents over the midpoint, so no bet.
    dashboard.fill_check(conn, Books([{"price": "0.50", "size": "150"}, {"price": "0.52", "size": "1000"}]))
    r = conn.execute("SELECT * FROM dash.best_bets").fetchone()
    assert not r["fill_ok"] and not r["eligible"]

    # A book that can't be read leaves the side as it was (the check runs again with each snapshot).
    assert dashboard.fill_check(conn, Books(None))["read"] == 0


def test_wallet_lists(conn, tmp_path):
    from sbmodel import discover
    (tmp_path / "sigorum.csv").write_text(
        "wallet,name,rating\n"
        "0xAbCdEf0123456789abcdef0123456789ABCDEF01,Sharp One,4.5\n"
        "https://polymarket.com/profile/x,not an address\n"
        "0xabcdef0123456789abcdef0123456789abcdef01,Sharp One again,4.5\n"
        "0x1111111111111111111111111111111111111111\n")
    assert discover.from_lists(conn, str(tmp_path)) == {"sigorum": 2}
    rows = conn.execute("SELECT wallet, name, discovered_via FROM sources ORDER BY wallet").fetchall()
    assert [r["wallet"] for r in rows] == ["0x1111111111111111111111111111111111111111",
                                           "0xabcdef0123456789abcdef0123456789abcdef01"]
    assert rows[1]["name"] == "Sharp One again" and rows[1]["discovered_via"] == ["list:sigorum"]


def test_sync_holds_back_first_reads_when_the_database_is_full(conn, monkeypatch):
    monkeypatch.setattr(config, "DB_STOP_NEW_MB", 0)
    conn.execute("INSERT INTO sources (wallet) VALUES ('0xnew1'), ('0xnew2')")
    conn.execute("INSERT INTO sources (wallet, last_synced_ts, last_sync_at) VALUES ('0xold', %s, now())", (NOW - 60,))
    conn.commit()
    stats = sync.sync_all(conn, FakeClient())
    assert stats["held_back"] == 2 and stats["wallets"] == 1


def test_a_quiet_wallet_already_read_is_not_held_back(conn, monkeypatch):
    """Read once with no trades, its last_synced_ts is still 0; it must be read again when the database is full."""
    monkeypatch.setattr(config, "DB_STOP_NEW_MB", 0)
    conn.execute("""INSERT INTO sources (wallet, heavy, last_sync_at) VALUES
                    ('0xquiet', false, now() - interval '3 days'), ('0xheavy', true, now() - interval '3 days'),
                    ('0xnew', false, NULL)""")
    conn.commit()
    stats = sync.sync_all(conn, FakeClient())
    assert stats["held_back"] == 2 and stats["wallets"] == 1
    assert [r["wallet"] for r in conn.execute(
        "SELECT wallet FROM sources WHERE last_sync_at > now() - interval '1 minute'")] == ["0xquiet"]


def test_leaderboard_profit_is_kept(conn, monkeypatch):
    from sbmodel import discover

    class Board:
        def leaderboard(self, period, sort_by, limit):
            if (period, sort_by) != ("all", "PNL"):
                return []
            return [{"user_id": "0xAAA", "user_name": "big", "pnl": "1500000.5", "vol": 9e7},
                    {"user_id": "0xbbb", "user_name": None, "pnl": 600000}]

    assert discover.from_leaderboards(conn, Board()) == 2
    rows = {r["wallet"]: r for r in conn.execute("SELECT wallet, name, lb_pnl, lb_vol FROM sources")}
    assert rows["0xaaa"]["lb_pnl"] == 1500000.5 and rows["0xaaa"]["lb_vol"] == 9e7 and rows["0xaaa"]["name"] == "big"
    assert rows["0xbbb"]["lb_pnl"] == 600000 and rows["0xbbb"]["lb_vol"] is None


def test_sync_only_named_wallets(conn):
    conn.execute("INSERT INTO sources (wallet) VALUES ('0xone'), ('0xtwo'), ('0xthree')")
    conn.commit()
    assert sync.sync_all(conn, FakeClient(), only=["0xtwo"])["wallets"] == 1
    synced = [r["wallet"] for r in conn.execute("SELECT wallet FROM sources WHERE last_sync_at IS NOT NULL")]
    assert synced == ["0xtwo"]


def test_cleanup_removes_bots_hedgers_and_idle_wallets(conn):
    from sbmodel import cleanup, discover
    conn.execute("INSERT INTO markets (condition_id, question, market_type, game_start) VALUES ('0xc1', 'q', 'moneyline', now())")
    tok = conn.execute("INSERT INTO tokens (token_id, condition_id, outcome_index) VALUES ('t1', '0xc1', 0) RETURNING id").fetchone()["id"]
    wallets = {  # wallet: (discovered_via, active, last_synced_ts, role, n_clv, flags, has a pick)
        "0xbot": ("trades:big-games", False, 0, None, None, [], False),
        "0xmm": ("lb:all:pnl", True, 5, "excluded", 80, ["heavy", "market_maker"], True),
        "0xthin": ("trades:big-games", True, 5, "thin", 3, [], True),
        "0xthinboard": ("lb:all:pnl", True, 5, "thin", 3, [], True),
        "0xnopicks": ("trades:big-games", True, 5, None, None, [], False),
        "0xtail": ("trades:big-games", True, 5, "tail", 90, [], True),
        "0xthin20": ("trades:big-games", True, 5, "thin", 20, [], True),
        "0xnew": ("lb:all:pnl", True, 0, None, None, [], False),
    }
    for w, (via, active, ts, role, n, flags, pick) in wallets.items():
        wid = conn.execute("""INSERT INTO sources (wallet, discovered_via, active, last_synced_ts)
                              VALUES (%s, ARRAY[%s], %s, %s) RETURNING id""", (w, via, active, ts)).fetchone()["id"]
        if role:
            conn.execute("""INSERT INTO scores (wallet, day, n_picks, n_settled, n_clv, wins, losses, pushes, staked,
                                                pnl, flags, eligible, role)
                            VALUES (%s, current_date, 1, 1, %s, 0, 0, 0, 0, 0, %s, false, %s)""", (w, n, flags, role))
        if pick:
            conn.execute("INSERT INTO picks (wallet_id, token, buy_usdc) VALUES (%s, %s, 10)", (wid, tok))
    conn.commit()

    out = cleanup.remove_wallets(conn, compact=False)
    assert out["database_mb"] > 0  # vacuumed in place, not rewritten
    left = {r["wallet"] for r in conn.execute("SELECT wallet FROM sources")}
    assert left == {"0xthinboard", "0xtail", "0xthin20", "0xnew"}
    assert out["removed"] == 4 and out["left"] == 4 and out["picks_deleted"] == 2
    assert out["archived"]["picks"] == 2 and out["archived"]["sources"] == 4  # kept before they went
    assert out["by_reason"] == {"bot": 1, "bot or hedger": 1, "low activity": 1, "no bets that count": 1}
    reasons = {r["wallet"]: r["reason"] for r in conn.execute("SELECT wallet, reason FROM removed_wallets")}
    assert reasons["0xmm"] == "bot or hedger: market_maker"
    assert conn.execute("SELECT count(*) AS n FROM scores WHERE wallet = '0xmm'").fetchone()["n"] == 0
    # Discovery doesn't bring a removed wallet back.
    discover._add(conn, "0xMM", "mm", None, "lb:week:pnl")
    discover._add(conn, "0xthin", None, None, "trades:big-games")
    discover._add(conn, "0xfresh", None, None, "lb:week:pnl")
    conn.commit()
    left = {r["wallet"] for r in conn.execute("SELECT wallet FROM sources")}
    assert "0xmm" not in left and "0xthin" not in left and "0xfresh" in left
    # A quiet wallet can come back after a while; a bot can't.
    conn.execute("UPDATE removed_wallets SET removed_at = now() - interval '31 days'")
    discover._add(conn, "0xmm", None, None, "lb:week:pnl")
    discover._add(conn, "0xthin", None, None, "trades:big-games")
    conn.commit()
    left = {r["wallet"] for r in conn.execute("SELECT wallet FROM sources")}
    assert "0xmm" not in left and "0xthin" in left


def _adds_wallets(conn):
    """A function that adds a tracked wallet with its latest score."""
    def wallet(w, role, n_clv, lag, se, lb_pnl=None, via="trades:big-games"):
        conn.execute("INSERT INTO sources (wallet, discovered_via, last_synced_ts, lb_pnl) VALUES (%s, ARRAY[%s], 5, %s)",
                     (w, via, lb_pnl))
        conn.execute("""INSERT INTO scores (wallet, day, n_picks, n_settled, n_clv, wins, losses, pushes, staked,
                                            pnl, flags, eligible, role, lag_clv, lag_clv_se)
                        VALUES (%s, current_date, 1, 1, %s, 0, 0, 0, 0, 0, '{}', false, %s, %s, %s)""",
                     (w, n_clv, role, lag, se))
    return wallet


def test_a_weak_cleanup_takes_only_the_neutral_wallets_that_lose_to_the_close(conn):
    """Hasan, Dec 26: "Remove 67 weak wallets once" (150+ bets then, 50+ since Dec 28). The nightly leaves them alone."""
    from sbmodel import cleanup
    wallet = _adds_wallets(conn)
    wallet("0xweak", "neutral", 200, -0.8, 0.5, 100_000, "lb:all:pnl")
    wallet("0xflat", "neutral", 200, -0.2, 0.5)                 # near zero, but below it
    wallet("0xabove", "neutral", 200, 0.8, 0.5)
    wallet("0xyoung", "neutral", 60, -0.8, 0.5)
    wallet("0xfew", "neutral", 49, -0.8, 0.5)
    wallet("0xproven", "neutral", 200, -0.8, 0.5, 2_000_000)
    wallet("0xhold", "neutral", 200, -0.8, 0.5, via="hold")
    wallet("0xsent", "neutral", 200, -0.8, 0.5, via="manual")
    wallet("0xfade", "fade", 200, -2.0, 0.5)
    wallet("0xthin", "thin", 3, 0.0, 0.5)                       # the ordinary cleanup would take it
    conn.commit()
    out = cleanup.remove_wallets(conn, compact=False, weak=True)
    assert out["by_reason"] == {"neutral": 3} and out["removed"] == 3
    gone = {r["wallet"]: r["reason"] for r in conn.execute("SELECT * FROM removed_wallets")}
    assert gone == {"0xweak": "neutral: loses to the close over 200 bets",
                    "0xyoung": "neutral: loses to the close over 60 bets",
                    "0xflat": "neutral: loses to the close over 200 bets"}
    wallet("0xweak2", "neutral", 200, -0.8, 0.5)
    conn.commit()
    assert cleanup.remove_wallets(conn, compact=False)["by_reason"] == {"low activity": 1}


def test_clearing_extras_takes_only_old_rows_nothing_reads(conn, monkeypatch):
    """Neutral wallets' older daily scores (Mondays stay) and the watcher's old trades, archived first; no wallet goes."""
    from pathlib import Path
    from sbmodel import archive, cleanup
    conn.execute(Path(cleanup.__file__).with_name("fastwatch.sql").read_text())
    for w in ("0xneutral", "0xtail"):
        conn.execute("INSERT INTO sources (wallet, discovered_via, last_synced_ts) VALUES (%s, ARRAY['lb:all:pnl'], 5)", (w,))
        for day in ("2026-12-13", "2026-12-14", "2026-12-15", "2026-12-16"):  # a Sunday to a Wednesday
            conn.execute("""INSERT INTO scores (wallet, day, n_picks, n_settled, n_clv, wins, losses, pushes, staked, pnl, flags,
                                                eligible, role)
                            VALUES (%s, %s, 1, 1, 60, 0, 0, 0, 0, 0, '{}', false, %s)""", (w, day, w[2:]))
    conn.execute("""INSERT INTO markets (condition_id, question, market_type, game_start)
                    VALUES ('0xover', 'q', 'moneyline', now() - interval '8 days'), ('0xahead', 'q', 'moneyline', now() + interval '1 day')""")
    for token, market, days in (("old", "0xover", 9), ("unknown", "0xgone", 9), ("ahead", "0xahead", 9), ("recent", "0xover", 6)):
        conn.execute("""INSERT INTO fast_trades (wallet, token_id, ts, condition_id, seen_at)
                        VALUES ('0xtail', %s, 1, %s, now() - make_interval(days => %s))""", (token, market, days))
    conn.commit()

    def rows():
        return ({(r["wallet"], r["day"].day) for r in conn.execute("SELECT wallet, day FROM scores")},
                {r["token_id"] for r in conn.execute("SELECT token_id FROM fast_trades")})
    before = rows()

    def fails(paths):
        raise RuntimeError("no upload")
    real = archive.upload
    monkeypatch.setattr(archive, "upload", fails)
    with pytest.raises(RuntimeError):
        cleanup.clear_extras(conn)
    assert rows() == before  # nothing goes unless it was archived
    monkeypatch.setattr(archive, "upload", real)

    assert cleanup.clear_extras(conn) == {"scores": 2, "fast_trades": 2}
    assert rows() == ({("0xneutral", 14), ("0xneutral", 16)} | {("0xtail", d) for d in (13, 14, 15, 16)}, {"ahead", "recent"})
    assert conn.execute("SELECT count(*) AS n FROM sources").fetchone()["n"] == 2
    assert cleanup.clear_extras(conn) == {"scores": 0, "fast_trades": 0}


def test_cleanup_removes_settled_neutral_wallets(conn):
    from sbmodel import cleanup, discover
    wallet = _adds_wallets(conn)
    wallet("0xsettled", "neutral", 200, 0.3, 0.5)
    wallet("0xboard", "neutral", 200, -0.2, 0.5, 100_000, "lb:all:pnl")    # a profit board doesn't keep it
    wallet("0xproven", "neutral", 200, 0.1, 0.5, 2_000_000, "lb:all:pnl")  # our proven winners stay
    wallet("0xleaning", "neutral", 200, 0.8, 0.5)                          # more than a standard error from zero
    wallet("0xyoung", "neutral", 120, 0.1, 0.9)                            # under 150 bets: could still move
    wallet("0xtail", "tail", 200, 3.0, 0.5)
    conn.commit()
    out = cleanup.remove_wallets(conn, compact=False)
    assert out["by_reason"] == {"neutral": 2} and out["removed"] == 2
    assert {r["wallet"] for r in conn.execute("SELECT wallet FROM sources")} == {
        "0xproven", "0xleaning", "0xyoung", "0xtail"}
    reasons = {r["wallet"]: r for r in conn.execute("SELECT * FROM removed_wallets")}
    assert reasons["0xsettled"]["reason"] == "neutral: no edge either way over 200 bets"
    assert reasons["0xboard"]["lag_clv"] == pytest.approx(-0.2)
    # Discovery leaves a settled neutral wallet out for 60 days, from the boards too; then it can come back.
    conn.execute("UPDATE removed_wallets SET removed_at = now() - interval '45 days'")
    discover._add(conn, "0xboard", None, None, "lb:all:pnl")
    discover._add(conn, "0xsettled", None, None, "trades:big-games")
    conn.commit()
    assert not {"0xboard", "0xsettled"} & {r["wallet"] for r in conn.execute("SELECT wallet FROM sources")}
    conn.execute("UPDATE removed_wallets SET removed_at = now() - interval '61 days'")
    discover._add(conn, "0xsettled", None, None, "trades:big-games")
    conn.commit()
    assert "0xsettled" in {r["wallet"] for r in conn.execute("SELECT wallet FROM sources")}


def test_nightly_cleanup_leaves_a_big_jump_for_a_look(conn):
    from sbmodel import cleanup
    for i in range(30):
        conn.execute("INSERT INTO sources (wallet, active) VALUES (%s, false)", (f"0xbot{i}",))
    for i in range(10):
        conn.execute("INSERT INTO sources (wallet) VALUES (%s)", (f"0xok{i}",))
    conn.commit()
    out = cleanup.remove_wallets(conn, max_share=0.05, tidy=False)
    assert out["removed"] == 0 and out["held"] == 30
    assert conn.execute("SELECT count(*) AS n FROM sources").fetchone()["n"] == 40
    assert conn.execute("SELECT count(*) AS n FROM removed_wallets").fetchone()["n"] == 0
    out = cleanup.remove_wallets(conn, compact=False)  # a manual run has no cap
    assert out["removed"] == 30 and out["left"] == 10


def test_cleanup_removes_only_the_named_wallets(conn):
    from sbmodel import cleanup
    for w, role, n, clv in [("0xneg", "neutral", 60, -1), ("0xpos", "neutral", 70, 0.1), ("0xother", "neutral", 200, 0),
                            ("0xnowtail", "tail", 90, 2), ("0xbot", "excluded", 80, 0), ("0xquiet", "thin", 5, 0)]:
        conn.execute("INSERT INTO sources (wallet, discovered_via, last_synced_ts) VALUES (%s, ARRAY['lb:all:pnl'], 5)", (w,))
        conn.execute("""INSERT INTO scores (wallet, day, n_picks, n_settled, n_clv, wins, losses, pushes, staked, pnl, flags,
                                            eligible, role, lag_clv, lag_clv_se)
                        VALUES (%s, current_date, 1, 1, %s, 0, 0, 0, 0, 0, '{wash}', false, %s, %s, 0.5)""", (w, n, role, clv))
    conn.commit()
    out = cleanup.remove_wallets(conn, compact=False, only=["0xNEG", "0xpos", "0xnowtail", "0xbot", "0xquiet", "0xgone"])
    assert out["removed"] == 4
    assert {r["wallet"] for r in conn.execute("SELECT wallet FROM sources")} == {"0xother", "0xnowtail"}
    reasons = {r["wallet"]: r["reason"] for r in conn.execute("SELECT wallet, reason FROM removed_wallets")}
    assert reasons == {"0xneg": "neutral: loses to the close over 60 bets", "0xpos": "neutral: no clear edge over 70 bets",
                       "0xbot": "bot or hedger: wash", "0xquiet": "low activity: removed by hand"}


def test_sync_reads_known_wallets_first_then_the_likeliest_tails(conn):
    conn.execute("""INSERT INTO sources (wallet, discovered_via, lb_pnl, last_synced_ts, last_sync_at) VALUES
                    ('0xbig', ARRAY['trades:big-games'], NULL, 0, NULL),
                    ('0xrich', ARRAY['lb:all:pnl'], 2000000, 0, NULL),
                    ('0xweek', ARRAY['lb:week:pnl'], NULL, 0, NULL),
                    ('0xold', ARRAY['trades:big-games'], NULL, %s, now() - interval '1 hour'),
                    ('0xolder', ARRAY['trades:big-games'], NULL, %s, now() - interval '2 hours')""",
                 (NOW - 60, NOW - 60))
    conn.commit()

    def read_now():
        return {r["wallet"] for r in conn.execute(
            "SELECT wallet FROM sources WHERE last_sync_at > now() - interval '1 minute'")}

    sync.sync_all(conn, FakeClient(), limit=3)
    assert read_now() == {"0xolder", "0xold", "0xweek"}  # the scored ones first, then a recent profit board
    sync.sync_all(conn, FakeClient(), limit=4)
    assert read_now() == {"0xolder", "0xold", "0xweek", "0xrich"}  # then lifetime profit


def test_export_lists_every_active_wallet(conn, capsys):
    from sbmodel import export
    conn.execute("""INSERT INTO sources (wallet, name, discovered_via, last_synced_ts, last_sync_at)
                    VALUES ('0xa', 'Ace', ARRAY['lb:all:pnl'], 100, now()), ('0xb', NULL, ARRAY['trades:big-games'], 0, NULL),
                           ('0xc', 'Cee', ARRAY['trades:big-games'], 100, now())""")
    conn.execute("UPDATE sources SET active = false WHERE wallet = '0xc'")
    conn.execute("""INSERT INTO scores (wallet, day, n_picks, n_settled, n_clv, wins, losses, pushes, staked, pnl, roi,
                                        units, lag_clv, lag_clv_se, shrunk_edge, results_edge, rating, by_sport,
                                        eligible, role)
                    VALUES ('0xa', current_date, 80, 70, 60, 40, 30, 0, 7000, 700, 0.1, 7, 2.0, 0.5, 1.2, 0.3, 0.84,
                            '{"nba": {"n": 50}, "nfl": {"n": 10}}', true, 'tail')""")
    conn.commit()
    assert export.print_csv(conn) == 2
    lines = [l[4:] for l in capsys.readouterr().out.splitlines() if l.startswith("CSV|")]
    assert lines[0].startswith("status,rank,name,wallet")
    assert lines[1].startswith("tail,1,Ace,0xa,https://polymarket.com/profile/0xa,nba nfl,70,60,40,30,7000,700,7.0,"
                               "10.0,2.00,0.50,1.20,0.30,,0.84,")
    assert lines[2].startswith("waiting,1,,0xb,")


def _scored(n, lag, raw, wins, stakes=None, price=0.5):
    """A wallet's picks: n moneyline bets at one price, lagged CLV lag ± 1, the first `wins` of them winners."""
    out = []
    for i in range(n):
        stake = stakes[i] if stakes else 100.0
        shares = stake / price
        won = i < wins
        out.append({"condition_id": f"c{i}", "buy_usdc": stake, "buy_shares": shares, "sell_shares": 0,
                    "avg_price": price, "lag_price": price, "market_type": "moneyline", "sport": "nba",
                    "settled": True, "payout": 1.0 if won else 0.0, "pnl": shares - stake if won else -stake,
                    "raw_clv": raw, "lag_clv": lag + (1 if i % 2 else -1)})
    return out


def test_tails_need_profit_and_fades_need_negative_clv_and_roi():
    # Closing-line edge 10 standard errors above zero, and up money: a tail, rated on CLV and results.
    t = scoring.score_wallet(_scored(100, 1.0, 0.5, 60), 0, 0, False)
    assert t["role"] == "tail" and t["units"] == 20 and t["roi"] == pytest.approx(0.2)
    clv = 1.0 * 100 / (100 + config.SHRINK_K)
    results = 100 * 2000 / 20000 * 100 / (100 + config.RESULTS_K)   # 10 cents a share, 100 equal bets
    assert t["shrunk_edge"] == pytest.approx(clv, abs=1e-4) and t["results_edge"] == pytest.approx(results, abs=1e-4)
    assert t["rating"] == pytest.approx(config.CLV_WEIGHT * clv + (1 - config.CLV_WEIGHT) * results, abs=1e-4)

    # The same closing-line edge while losing money: no longer a tail, and its losses pull its rating down.
    lo = scoring.score_wallet(_scored(100, 1.0, 0.5, 40), 0, 0, False)
    assert lo["role"] == "neutral" and lo["units"] == -20 and lo["rating"] < config.CLV_WEIGHT * clv

    # A fade: lagged and raw CLV below zero and losing money. Its rating is its closing-line edge alone.
    f = scoring.score_wallet(_scored(100, -1.0, -0.5, 40), 0, 0, False)
    assert f["role"] == "fade" and f["rating"] == pytest.approx(-clv, abs=1e-4)
    # Losing with the line moving against it later, but beating the close from its own fills: not a fade.
    assert scoring.score_wallet(_scored(100, -1.0, 0.5, 40), 0, 0, False)["role"] == "neutral"
    # Winning despite negative CLV: not a fade either.
    assert scoring.score_wallet(_scored(100, -1.0, -0.5, 60), 0, 0, False)["role"] == "neutral"

    # One huge winning bet among 99 small losers counts as about one try, so its results barely move the rating.
    stakes = [10_000.0] + [10.0] * 99
    w = scoring.score_wallet(_scored(100, 1.0, 0.5, 1, stakes), 0, 0, False)
    n_eff = sum(stakes) ** 2 / sum(x * x for x in stakes)
    assert n_eff < 1.3 and w["role"] == "tail" and w["units"] == pytest.approx(9010 / 10)
    assert w["results_edge"] == pytest.approx(100 * 9010 / 21980 * n_eff / (n_eff + config.RESULTS_K), abs=1e-4)
    assert w["results_edge"] < 0.06


def test_refunded_markets_do_not_count():
    # A wallet that buys markets Polymarket will refund at 50/50 for 49c: a sure cent and a "beat the close" every
    # time (the market closes at 50c), but no side. It isn't a tail: it has no bets that count.
    refunds = [dict(p, avg_price=0.49, lag_price=0.49, payout=0.5, pnl=p["buy_shares"] * 0.5 - p["buy_usdc"],
                    raw_clv=1.0, lag_clv=1.0, condition_id=f"r{i}") for i, p in enumerate(_scored(80, 1.0, 1.0, 0, price=0.49))]
    assert all(scoring.classify(p) == "refunded" for p in refunds)
    v = scoring.score_wallet(refunds, 0, 0, False)
    assert v["role"] == "thin" and v["n_clv"] == 0 and v["n_settled"] == 0 and v["pnl"] == 0 and "refunds" in v["flags"]
    # Beside real bets, they're left out and the real ones are judged as usual: the same as without them.
    real = _scored(100, 1.0, 0.5, 60)
    both, alone = scoring.score_wallet(real + refunds, 0, 0, False), scoring.score_wallet(real, 0, 0, False)
    assert both["role"] == alone["role"] == "tail" and "refunds" in both["flags"] and "refunds" not in alone["flags"]
    assert {k: both[k] for k in ("n_clv", "pnl", "lag_clv", "rating", "wins", "pushes")} == {
        k: alone[k] for k in ("n_clv", "pnl", "lag_clv", "rating", "wins", "pushes")}
    # A market still waiting at 50c, not refunded yet, counts as usual.
    assert scoring.classify(dict(refunds[0], settled=False, payout=None)) is None


def test_lifetime_record_sets_the_starting_rating():
    clv = 1.0 * 100 / (100 + config.SHRINK_K)
    w_clv = config.SHRINK_K / (100 + config.SHRINK_K)          # weight left on the start, CLV part
    w_res = config.RESULTS_K / (100 + config.RESULTS_K)        # and results part (100 equal bets)

    # Beats the closing line but down $2,000 over 90 days: neutral on its own...
    slump = _scored(100, 1.0, 0.5, 40)
    assert scoring.score_wallet(slump, 0, 0, False)["role"] == "neutral"
    # ...but a lighter tail as a lifetime winner: +$100k on $1.01M before these 90 days (10c a share at 0.50).
    lt = scoring.score_wallet(slump, 0, 0, False, lifetime=(98_000, 1_010_000))
    m_life = 100 * 1_000_000 / 10_000
    start = 100 * 100_000 / 1_000_000 * 0.5 * m_life / (m_life + config.RESULTS_K)
    assert lt["role"] == "light_tail" and lt["life_edge"] == pytest.approx(start, abs=1e-4)
    results = -100 * 2000 / 20000 * 100 / (100 + config.RESULTS_K)
    expected = (config.CLV_WEIGHT * (clv + start * w_clv)
                + (1 - config.CLV_WEIGHT) * (results + start * w_res))
    assert lt["rating"] == pytest.approx(expected, abs=1e-4) and lt["rating"] > 0

    # Down for its lifetime, or no record before these 90 days (lifetime volume no bigger than their stake):
    # not a lighter tail.
    assert scoring.score_wallet(slump, 0, 0, False, lifetime=(-5_000, 1_010_000))["role"] == "neutral"
    none_before = scoring.score_wallet(slump, 0, 0, False, lifetime=(98_000, 9_000))
    assert none_before["role"] == "neutral" and none_before["life_edge"] == 0

    # A tail whose lifetime before the 90 days lost money starts below zero, so it rates lower.
    win = _scored(100, 1.0, 0.5, 60)
    plain = scoring.score_wallet(win, 0, 0, False)
    lost_before = scoring.score_wallet(win, 0, 0, False, lifetime=(-50_000, 1_010_000))
    assert lost_before["role"] == "tail" and lost_before["life_edge"] < 0 and lost_before["rating"] < plain["rating"]

    # A hold whose 90 days turn up money is a tail at the next nightly: the tail rule is checked first.
    assert lt["role"] == "light_tail"
    up = scoring.score_wallet(_scored(100, 1.0, 0.5, 60), 0, 0, False, lifetime=(102_000, 1_010_000))
    assert up["role"] == "tail"

    # Fades keep their rule and their closing-line-only rating.
    f = scoring.score_wallet(_scored(100, -1.0, -0.5, 40), 0, 0, False, lifetime=(500_000, 5_000_000))
    assert f["role"] == "fade" and f["rating"] == pytest.approx(-clv, abs=1e-4)


def test_ratings_per_sport_lean_toward_the_sport_record():
    from sbmodel import config
    # 100 NBA bets at +3 points of CLV and 60 NHL bets at -1, 60% winners in both at 0.50: a tail.
    nba = _scored(100, 3.0, 2.0, 60)
    nhl = [dict(p, sport="nhl", condition_id="h" + p["condition_id"]) for p in _scored(60, -1.0, 0.5, 36)]
    t = scoring.score_wallet(nba + nhl, 0, 0, False)
    assert t["role"] == "tail"
    k, kr, w = config.SHRINK_K, config.RESULTS_K, config.CLV_WEIGHT
    n, lag = 160, (100 * 3.0 + 60 * -1.0) / 160
    clv_part = lag * n / (n + k)
    res_part = t["results_edge"]
    assert t["rating"] == pytest.approx(w * clv_part + (1 - w) * res_part, abs=1e-3)
    # Each sport: the CLV part moves toward the sport's CLV by its bets (k = 150), results toward its P&L per share
    # bought (k = 1000). Winners make 50 per share bought here, losers -50: 10 a share on average in both.
    for sport, m, sl in (("nba", 100, 3.0), ("nhl", 60, -1.0)):
        c = clv_part + (sl - clv_part) * m / (m + k)
        r = res_part + (10.0 - res_part) * m / (m + kr)
        assert t["by_sport"][sport]["rating"] == pytest.approx(w * c + (1 - w) * r, abs=1e-3)
    assert t["by_sport"]["nba"]["rating"] > t["rating"] > t["by_sport"]["nhl"]["rating"]

    # A fade's rating in a sport is its shrunk CLV moved toward its CLV there.
    f = scoring.score_wallet(_scored(100, -1.0, -0.5, 40), 0, 0, False)
    assert f["role"] == "fade"
    assert f["by_sport"]["nba"]["rating"] == pytest.approx(f["rating"] + (-1.0 - f["rating"]) * 100 / 250, abs=1e-3)


def test_holds_add_confidence_not_edge(conn):
    """Holds (role light_tail; Dec 15, Hasan): a lifetime winner down over the 90 days no longer moves our chance,
    edge or stake. Backing a side it adds 10 to the side's confidence and is named "(hold)" there; on the other side
    it is named among those against and takes nothing off. The model with holds at half weight, the rule before, is
    kept for the shadow log, and hold_weight 0.5 brings that rule back."""
    import math
    from sbmodel import grading
    lg = lambda x: 1 / (1 + math.exp(-x))  # noqa: E731
    soon = conn.execute("SELECT now() + interval '10 hours' AS t").fetchone()["t"]
    game = {"game_start_ts": soon, "event_title": "Stars vs. Wild", "question": "Stars vs. Wild", "condition_id": "l"}
    _card_positions(conn, [
        # The Stars: a tail at three times its stake (0.36, capped at 0.15 in log-odds) and a hold at its usual stake
        # (2 points, 0.08 at full weight). The Wild: a hold at 1 point (0.04).
        dict(game, outcome="Stars", token_id="lA", wallet="w1", name="tail", role="tail", rating=3.0,
             stake=300, median_stake=100, avg_price=0.50, role_rank=1),
        dict(game, outcome="Stars", token_id="lA", wallet="w7", name="seven", role="light_tail", rating=2.0,
             stake=100, median_stake=100, avg_price=0.50, role_rank=1),
        dict(game, outcome="Wild", token_id="lB", wallet="w8", name="eight", role="light_tail", rating=1.0,
             stake=100, median_stake=100, avg_price=0.50, role_rank=2)])
    for token, outcome in (("lA", "Stars"), ("lB", "Wild")):
        conn.execute("INSERT INTO dash.sides_snap (token_id, condition_id, outcome, price, price_at, bid, ask,"
                     " volume_24h, book_at) VALUES (%s, 'l', %s, 0.50, now(), 0.50, 0.50, 5000, now())",
                     (token, outcome))
    conn.commit()

    def sides():
        return {r["token_id"]: r for r in conn.execute("SELECT * FROM dash.sides_scored").fetchall()}

    s = sides()
    a, b = s["lA"], s["lB"]
    cost = 0.5 + 0.05 * 0.25
    # Only the tail moves the Stars: 0.15 in log-odds; the holds count 0.
    assert a["s_raw"] == pytest.approx(0.15, abs=1e-4) and a["p_model"] == pytest.approx(lg(0.15), abs=1e-4)
    edge = 100 * (lg(0.15) - cost)
    assert a["edge_pts"] == pytest.approx(edge, abs=0.01)
    # One hold backs the Stars and one is against them: +10 confidence, nothing off.
    assert a["holds_for"] == 1 and a["hold_s"] == pytest.approx(0.08 - 0.04, abs=1e-4) and a["tails_for"] == 1
    assert a["confidence"] == math.floor(10 * (edge / 0.75 + 1))
    assert a["backed_by"] == "tail, seven (hold)" and a["against"] == "eight (hold)"
    assert b["holds_for"] == 1 and b["backed_by"] == "eight (hold)" and b["against"] == "tail, seven (hold)"
    # The rule before Dec 15, holds at half weight, kept for the shadow log: 0.15 + 0.04 - 0.02 in log-odds.
    assert a["p_holds_half"] == pytest.approx(lg(0.17), abs=1e-4)
    assert a["edge_holds_half"] == pytest.approx(100 * (lg(0.17) - cost), abs=0.01)
    assert grading.log_shadow(conn) >= 1
    row = conn.execute("SELECT * FROM card_shadow WHERE token_id = 'lA'").fetchone()
    assert row["holds_for"] == 1 and row["edge_holds_half"] == a["edge_holds_half"]
    assert row["hold_s"] == a["hold_s"] and row["edge_pts"] == a["edge_pts"]
    # hold_weight 0.5 brings the old rule back.
    conn.execute("UPDATE model_params SET value = 0.5 WHERE key = 'hold_weight'")
    conn.commit()
    assert sides()["lA"]["p_model"] == pytest.approx(lg(0.17), abs=1e-4)
    conn.execute("UPDATE model_params SET value = 0 WHERE key = 'hold_weight'")
    conn.commit()


def _game_with_a_pick(conn, wid, cid, age_days, settled=True):
    conn.execute("""INSERT INTO markets (condition_id, sport, market_type, game_start, closed)
                    VALUES (%s, 'nba', 'moneyline', now() - make_interval(days => %s), true)""", (cid, age_days))
    tid = conn.execute("INSERT INTO tokens (token_id, condition_id, outcome_index) VALUES (%s, %s, 0) RETURNING id",
                       (cid + "a", cid)).fetchone()["id"]
    conn.execute("""INSERT INTO picks (wallet_id, token, first_at, last_at, buy_shares, buy_usdc, avg_price, close_price,
                                       raw_clv, lag_price, lag_clv, payout, pnl, settled)
                    VALUES (%s, %s, 1, 1, 200, 100, 0.5, 0.55, 5, 0.52, 3, 1, 100, %s)""", (wid, tid, settled))
    conn.execute("INSERT INTO price_fetches (token, window_start, window_end, n_points) VALUES (%s, 0, 1, 5)", (tid,))
    return tid


def test_scoring_reads_only_the_last_90_days(conn, monkeypatch):
    monkeypatch.setattr(config, "MIN_SETTLED", 1)
    wid = conn.execute("INSERT INTO sources (wallet) VALUES ('0xw') RETURNING id").fetchone()["id"]
    _game_with_a_pick(conn, wid, "0xold", 120)
    _game_with_a_pick(conn, wid, "0xnew", 10)
    conn.commit()
    scoring.score_all(conn)
    assert conn.execute("SELECT n_settled FROM scores WHERE wallet = '0xw'").fetchone()["n_settled"] == 1


def _rows(path):
    import csv
    import gzip
    with gzip.open(path, "rt") as f:
        return list(csv.DictReader(f))


def test_retention_drops_old_games_but_keeps_the_paper_log(conn, archived):
    from sbmodel import prune
    wid = conn.execute("INSERT INTO sources (wallet) VALUES ('0xw') RETURNING id").fetchone()["id"]
    for cid, age in (("0xold", 120), ("0xlogged", 120), ("0xnew", 10)):
        _game_with_a_pick(conn, wid, cid, age)
    conn.execute("""INSERT INTO paper_picks (token_id, condition_id, game_start, is_pick, mode, price, cost, p_model)
                    VALUES ('0xloggeda', '0xlogged', now() - interval '120 days', true, 'paper', 0.5, 0.51, 0.55)""")
    conn.commit()
    assert prune.expire(conn, 100) == {"picks": 1, "price_fetches": 1, "tokens": 1, "markets": 1}
    assert {r["condition_id"] for r in conn.execute("SELECT condition_id FROM markets")} == {"0xlogged", "0xnew"}
    assert conn.execute("SELECT count(*) AS n FROM picks").fetchone()["n"] == 2
    # What went is in the archive, in the research extract's columns, and was uploaded before the delete.
    files = {p.name.split("-retention-")[1]: p for p in archived}
    assert sorted(files) == ["markets.csv.gz", "picks.csv.gz", "price_fetches.csv.gz", "tokens.csv.gz"]
    assert [r["condition_id"] for r in _rows(files["markets.csv.gz"])] == ["0xold"]
    pick = _rows(files["picks.csv.gz"])[0]
    assert pick["wallet_id"] == str(wid) and pick["settled"] == "t" and float(pick["buy_usdc"]) == 100
    assert prune.expire(conn, 100) == {"picks": 0, "price_fetches": 0, "tokens": 0, "markets": 0}
    assert len(archived) == 4  # nothing to delete, nothing uploaded


def test_nothing_is_deleted_when_the_archive_upload_fails(conn, monkeypatch):
    from sbmodel import archive, prune

    def down(paths):
        raise RuntimeError("GitHub is down")
    monkeypatch.setattr(archive, "upload", down)
    wid = conn.execute("INSERT INTO sources (wallet) VALUES ('0xw') RETURNING id").fetchone()["id"]
    _game_with_a_pick(conn, wid, "0xold", 120)
    conn.commit()
    with pytest.raises(RuntimeError):
        prune.expire(conn, 100)
    assert conn.execute("SELECT count(*) AS n FROM picks").fetchone()["n"] == 1
    assert conn.execute("SELECT count(*) AS n FROM markets").fetchone()["n"] == 1
