"""research/tape.py (catalogue, OrderFilled decoding, the chain loop against a fake HyperSync) and
research/tape_board.py (on a tiny tape; skipped without pandas and duckdb)."""
import asyncio
import gzip
import json
import sys
import types

import pytest

from research import tape as T

GS = 1_797_000_000
WALLET = "0x" + "ab" * 20
OTHER = "0x" + "cd" * 20


def word(n: int) -> str:
    return f"{n:064x}"


def log_data(side, token, maker_amt, taker_amt, fee=0):
    return "0x" + word(side) + word(token) + word(maker_amt) + word(taker_amt) + word(fee) + word(0) + word(0)


def topic_addr(a: str) -> str:
    return "0x" + "0" * 24 + a[2:]


def test_order_filled_topic():
    hs = pytest.importorskip("hypersync")
    sig = "OrderFilled(bytes32,address,address,uint8,uint256,uint256,uint256,uint256,bytes32,bytes32)"
    assert hs.signature_to_topic0(sig) == T.ORDER_FILLED


def test_decode_buy_by_a_resting_order():
    topics = [T.ORDER_FILLED, "0x" + "11" * 32, topic_addr(WALLET), topic_addr(OTHER)]
    f = T.decode_fill(topics, log_data(0, 123, 55_000_000, 100_000_000, 10_000), T.EXCHANGES["c"])
    assert f == {"wallet": WALLET, "role": "m", "side": "B", "token": "123", "usdc": 55.0, "shares": 100.0,
                 "fee": 0.01, "ex": "c"}


def test_decode_sell_by_the_taker_order():
    ex = T.EXCHANGES["n"]
    topics = [T.ORDER_FILLED, "0x" + "22" * 32, topic_addr(WALLET), topic_addr(ex)]
    f = T.decode_fill(topics, log_data(1, 7, 40_000_000, 22_000_000), ex.upper().replace("0X", "0x"))
    assert (f["role"], f["side"], f["shares"], f["usdc"], f["ex"]) == ("t", "S", 40.0, 22.0, "n")


def gamma_event(slug, markets):
    return {"slug": slug, "title": "Spurs vs. Mavericks", "startTime": "2026-12-10T01:00:00Z", "markets": markets}


def gamma_market(cid, smt, tokens, closed=True, prices=("1", "0")):
    return {"conditionId": cid, "question": "Spurs vs. Mavericks", "sportsMarketType": smt,
            "gameStartTime": "2026-12-10 01:00:00+00", "outcomes": '["Spurs", "Mavericks"]',
            "clobTokenIds": json.dumps(tokens), "outcomePrices": json.dumps(list(prices)), "closed": closed}


def test_event_rows_keep_scored_game_markets():
    ev = gamma_event("nba-sas-dal-2026-12-09", [gamma_market("0xa", "moneyline", ["1", "2"]),
                                               gamma_market("0xb", "points", ["3", "4"])])     # a prop: not scored
    rows = T.event_rows(ev, {"nba"})
    assert [(r["token"], r["outcome_index"], r["payout"], r["sport"]) for r in rows] == \
        [("1", 0, 1.0, "nba"), ("2", 1, 0.0, "nba")]
    assert rows[0]["gs"] == 1796864400   # 2026-12-10 01:00 UTC
    assert T.event_rows({**ev, "slug": "nba-champion-2027"}, {"nba"}) == []        # a future, not a game


def test_merge_catalogue_keeps_numbers():
    old = [{"tid": "1", "token": "a", "closed": "False"}, {"tid": "2", "token": "b", "closed": "False"}]
    new = [{"token": "b", "closed": True}, {"token": "c", "closed": False}]
    m = T.merge_catalogue(old, new)
    assert [(int(r["tid"]), r["token"], r["closed"]) for r in m] == [(1, "a", "False"), (2, "b", True), (3, "c", False)]


class FakeLog:
    def __init__(self, block, idx, topics, data, address):
        self.block_number, self.log_index, self.topics, self.data, self.address = block, idx, topics, data, address


def fake_hypersync(logs, head):
    """A HyperSync stand-in: serves `logs` (sorted by block) in pages of two blocks."""
    mod = types.ModuleType("hypersync")

    class Q:
        def __init__(self, from_block, to_block, logs, field_selection):
            self.from_block, self.to_block = from_block, to_block

    class Client:
        def __init__(self, cfg):
            pass

        async def get_height(self):
            return head

        async def get(self, q):
            end = min(q.from_block + 2, q.to_block)
            got = [lg for lg in logs if q.from_block <= lg.block_number < end]
            blocks = [types.SimpleNamespace(number=hex(b), timestamp=hex(GS - 10_000 + b))
                      for b in sorted({lg.block_number for lg in got})]
            return types.SimpleNamespace(next_block=end, data=types.SimpleNamespace(logs=got, blocks=blocks))

        async def stream(self, q, cfg):
            outer = self

            class St:
                def __init__(self):
                    self.b = q.from_block

                async def recv(self):
                    if self.b >= q.to_block:
                        return None
                    res = await outer.get(Q(self.b, q.to_block, None, None))
                    self.b = res.next_block
                    return res

                async def close(self):
                    pass
            return St()

    mod.HypersyncClient = Client
    mod.StreamConfig = lambda **k: k
    mod.Query = Q
    for name in ("BlockField", "LogField"):
        setattr(mod, name, types.SimpleNamespace(**{k: k for k in (
            "NUMBER", "TIMESTAMP", "BLOCK_NUMBER", "LOG_INDEX", "ADDRESS", "TOPIC0", "TOPIC1", "TOPIC2", "TOPIC3",
            "DATA")}))
    mod.ClientConfig = lambda **k: k
    mod.FieldSelection = lambda **k: k
    mod.LogSelection = lambda **k: k
    return mod


@pytest.mark.parametrize("concurrency", [1, 16])
def test_chain_loop_writes_parts_and_moves_the_cursor(tmp_path, monkeypatch, concurrency):
    monkeypatch.setattr(T, "CONCURRENCY", concurrency)
    ex = T.EXCHANGES["c"]
    t = [T.ORDER_FILLED, "0x" + "33" * 32, topic_addr(WALLET), topic_addr(OTHER)]
    logs = [FakeLog(10, 0, t, log_data(0, 1, 50_000_000, 100_000_000), ex),       # a catalogue token
            FakeLog(11, 3, t, log_data(0, 999, 5_000_000, 10_000_000), ex),       # not sports
            FakeLog(14, 1, t, log_data(1, 1, 20_000_000, 12_000_000), ex)]
    monkeypatch.setitem(sys.modules, "hypersync", fake_hypersync(logs, head=10 + 6 + T.CONFIRMATIONS))
    monkeypatch.setattr(T, "WORK", tmp_path)
    monkeypatch.setattr(T, "PART_BLOCKS", 5)
    monkeypatch.setenv("HYPERSYNC_API", "x")
    stats = asyncio.run(T.read_chain(None, {"1": 7}, {"next_block": 10}, deadline=1e12))
    assert stats["next_block"] == 16 and stats["parts"] == 2 and stats["kept"] == 2 and stats["logs"] == 3
    with gzip.open(tmp_path / "fills-000000010-000000015.csv.gz", "rt") as f:
        rows = f.read().splitlines()
    assert rows[0].split(",") == T.FILL_COLS
    assert rows[1].split(",") == [str(GS - 10_000 + 10), "10", "0", "c", WALLET, "m", "B", "7", "50.0", "100.0", "0.0"]
    assert len(rows) == 3 and rows[2].split(",")[6:10] == ["S", "7", "12.0", "20.0"]
    with gzip.open(tmp_path / "unknown-000000010.csv.gz", "rt") as f:
        assert f.read().splitlines()[1] == "999,1"
    assert json.loads((tmp_path / "state.json").read_text())["next_block"] == 16


def test_chain_keeps_a_partial_part_when_time_is_up(tmp_path, monkeypatch):
    ex = T.EXCHANGES["c"]
    t = [T.ORDER_FILLED, "0x" + "33" * 32, topic_addr(WALLET), topic_addr(OTHER)]
    logs = [FakeLog(10, 0, t, log_data(0, 1, 50_000_000, 100_000_000), ex)]
    monkeypatch.setitem(sys.modules, "hypersync", fake_hypersync(logs, head=100 + T.CONFIRMATIONS))
    monkeypatch.setattr(T, "WORK", tmp_path)
    monkeypatch.setenv("HYPERSYNC_API", "x")
    hs = sys.modules["hypersync"]
    served = []
    real_get = hs.HypersyncClient.get

    async def get(self, q):
        served.append(q.from_block)
        return await real_get(self, q)
    monkeypatch.setattr(hs.HypersyncClient, "get", get)
    monkeypatch.setattr(T.time, "time", lambda: 5 if served else 0)     # the deadline (1) passes after one page
    stats = asyncio.run(T.read_chain(None, {"1": 7}, {"next_block": 10}, deadline=1))
    assert stats["next_block"] == 12 and stats["kept"] == 1
    assert (tmp_path / "fills-000000010-000000012.csv.gz").exists()
    assert json.loads((tmp_path / "state.json").read_text())["next_block"] == 12


def test_chain_needs_a_token(monkeypatch):
    monkeypatch.setitem(sys.modules, "hypersync", fake_hypersync([], head=100))
    monkeypatch.delenv("HYPERSYNC_API", raising=False)
    with pytest.raises(RuntimeError, match="HYPERSYNC_API"):
        asyncio.run(T.read_chain(None, {}, {}, deadline=1e12))


def test_board_on_a_tiny_tape(tmp_path):
    pytest.importorskip("pandas")
    pytest.importorskip("duckdb")
    from research import tape_board as B
    cols = T.CAT_COLS
    cat = []
    fills = []
    tid = 0
    for g in range(60):                     # 60 settled games, outcome 0 wins half of them
        gs = GS + g * 86400
        win0 = g % 2 == 0
        for oi in (0, 1):
            tid += 1
            cat.append({"tid": tid, "token": f"t{tid}", "condition_id": f"0x{g}", "outcome_index": oi,
                        "outcome": "x", "sport": "nba", "market_type": "moneyline", "line": "", "gs": gs,
                        "event_slug": "s", "closed": True, "payout": float(win0 == (oi == 0)), "neg_risk": False})
        t0 = tid - 1                        # outcome 0's tid
        # Our wallet buys outcome 0 at 0.50 two hours out; the price then moves to 0.55 (the close).
        fills.append([gs - 7200, 1, 0, "c", WALLET, "t", "B", t0, 50.0, 100.0, 0.0])
        fills.append([gs - 7200, 1, 1, "c", OTHER, "m", "S", t0, 50.0, 100.0, 0.0])
        fills.append([gs - 300, 2, 0, "c", OTHER, "t", "B", t0, 55.0, 100.0, 0.0])
        fills.append([gs + 600, 3, 0, "c", OTHER, "t", "B", t0, 99.0, 100.0, 0.0])     # in play: no pick
    T.write_csv_gz(tmp_path / "catalogue.csv.gz", cols, cat)
    T.write_csv_gz(tmp_path / "fills-000000001-000000009.csv.gz", T.FILL_COLS, fills)
    df = B.board(tmp_path / "catalogue.csv.gz", str(tmp_path / "fills-*.csv.gz"))
    me = df.set_index("wallet").loc[WALLET]
    assert me["n"] == 60 and me["raw_clv"] == pytest.approx(5.0) and me["lag_clv"] == pytest.approx(5.0)
    assert me["role"] == "neutral" or me["lag_se"] == pytest.approx(0.0)
    out, _ = B.summarize(df, {OTHER.lower(): "tracked"})
    assert out["wallets"] == len(df)


def test_gamma_windows_split_when_offsets_run_out():
    from datetime import datetime, timezone

    class Http:
        def __init__(self):
            self.calls = []

        def get(self, url, params):
            t = datetime.fromisoformat(params["end_date_min"].replace("Z", "+00:00"))
            u = datetime.fromisoformat(params["end_date_max"].replace("Z", "+00:00"))
            self.calls.append((t, u, params["offset"]))
            if params["closed"] == "false":
                return []
            if (u - t).total_seconds() > 86400 and params["offset"] >= 100:
                return {"_status": 422, "_text": "offset too large, use /events/keyset"}
            # 150 events a day, ids by the day
            day = int(t.timestamp() // 86400)
            ids = [{"id": f"{day}-{i}"} for i in range(150)][params["offset"]:params["offset"] + 100]
            return ids

    h = Http()
    t0 = datetime(2026, 5, 1, tzinfo=timezone.utc)
    evs = list(T.gamma_events(h, t0, t0.replace(day=3), step_days=2))
    assert len({e["id"] for e in evs}) == 300       # both days whole, after the 2-day window was split


def test_recent_days_go_first_then_the_older_gap(monkeypatch):
    monkeypatch.setattr(T, "RECENT_DAYS", 90)
    state = {"next_block": 86_175_000}
    todo = T.plan_ranges(state, head=99_000_000)
    p = 99_000_000 - 90 * T.BLOCKS_PER_DAY
    p -= p % T.PART_BLOCKS
    assert todo == [[p, None], [86_175_000, p]] and state["recent_first"]
    # Later runs keep the saved plan.
    assert T.plan_ranges({"todo": todo, "recent_first": True}, head=99_100_000) == todo
    # A tape read before the Protocol V2 exchange was added carries on where research/tape_positions.py stopped, once.
    old = {"todo": [[99_469_992, None], [86_175_000, p]], "recent_first": True}
    todo = T.plan_ranges(old, head=99_700_000)
    assert todo == [[T.POSITIONS_READ_TO, None], [86_175_000, p]] and old["positions"]
    todo = [[99_700_000, None], [86_175_000, p]]
    assert T.plan_ranges({**old, "todo": todo}, head=99_800_000) == todo


def test_chain_reads_the_head_range_then_the_gap(tmp_path, monkeypatch):
    ex = T.EXCHANGES["c"]
    t = [T.ORDER_FILLED, "0x" + "33" * 32, topic_addr(WALLET), topic_addr(OTHER)]
    logs = [FakeLog(12, 0, t, log_data(0, 1, 50_000_000, 100_000_000), ex),
            FakeLog(31, 0, t, log_data(0, 1, 50_000_000, 100_000_000), ex)]
    monkeypatch.setitem(sys.modules, "hypersync", fake_hypersync(logs, head=35 + T.CONFIRMATIONS))
    monkeypatch.setattr(T, "WORK", tmp_path)
    monkeypatch.setattr(T, "PART_BLOCKS", 10)
    monkeypatch.setenv("HYPERSYNC_API", "x")
    stats = asyncio.run(T.read_chain(None, {"1": 7}, {"todo": [[30, None], [10, 30]], "recent_first": True},
                                     deadline=1e12))
    assert stats["kept"] == 2 and not stats["more"] and stats["todo"] == [[35, None]]
    names = sorted(p.name for p in tmp_path.glob("fills-*"))
    assert names == ["fills-000000010-000000020.csv.gz", "fills-000000020-000000030.csv.gz",
                     "fills-000000030-000000035.csv.gz"]
