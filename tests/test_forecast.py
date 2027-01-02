"""Our own price forecast: its inputs (sbmodel/forecast_inputs.py), what it reads (forecast_feed.py), its say in the rules and its
paper bets (forecast.py). The refit and the trade store have tests of their own (test_forecast_learn.py)."""
import json
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import numpy as np
import pytest
from test_rules import Books, News, _setup

from sbmodel import dashboard, forecast, forecast_feed, rules
from sbmodel import forecast_inputs as F

NOW = int(time.time())
SHARP, CROWD, MAKER = "0x" + "aa" * 20, "0x" + "bb" * 20, "0x" + "cc" * 20
PRM = dict(rules.DEFAULTS, rule_forecast=1)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """forecast.py reads the time as NOW, which the trades and starts here are set from, so it doesn't matter how long after loading
    this file a test runs. The database's now() stays the real time."""
    monkeypatch.setattr(forecast, "time", SimpleNamespace(time=lambda: NOW))


# ---- a small world: markets, trades and order books, served as Polymarket's feeds serve them ----------------------------------

class World:
    """markets: Gamma rows by condition id; rows: every fill, oldest first; bids: token -> (best bid, its shares, best ask)."""
    calls = 0

    def __init__(self):
        self.markets, self.rows, self.bids, self.booked = {}, [], {}, []

    def market(self, cond, kind="spreads", outcomes=("Nets", "Trail Blazers"), slug="nba-bkn-por-2026-12-27", hours=10.0, line=-4.5, **kw):
        start = datetime.fromtimestamp(NOW + hours * 3600, timezone.utc).isoformat()
        self.markets[cond] = {
            "conditionId": cond, "question": f"{kind} {line}", "sportsMarketType": kind, "line": line, "gameStartTime": start,
            "outcomes": json.dumps(outcomes), "clobTokenIds": json.dumps([cond + "A", cond + "B"]), "closed": False,
            "events": [{"slug": slug, "title": "Trail Blazers vs. Nets"}], **kw}
        return self

    def trade(self, minutes_ago, cond, price, shares, buy=True, side="A", who=CROWD):
        """An order that takes `shares` of one outcome from a resting order at `price`."""
        ts = NOW - int(minutes_ago * 60)
        for wallet, bought, taker in ((MAKER, not buy, False), (who, buy, True)):
            self.rows.append({"condition_id": cond, "token_id": cond + side, "proxy_wallet": wallet, "side": "BUY" if bought else "SELL",
                              "price": price, "size": shares, "timestamp": ts, "transaction_hash": f"0x{len(self.rows) // 2:x}", "taker": taker})
        self.rows.sort(key=lambda r: r["timestamp"])
        return self

    # the client's side
    def gamma_sports(self):
        return [{"sport": s} for s in ("nba", "epl", "atp", "cs2")]

    def gamma_sports_markets(self, kind, since, until, min_volume, closed=False):
        return [m for m in self.markets.values() if m["sportsMarketType"] == kind and m["closed"] is closed]

    def gamma_markets(self, conds):
        return [self.markets[c] for c in conds if c in self.markets]

    def market_trades(self, conds, taker_only):
        assert len(conds) <= 20
        return ({k: v for k, v in r.items() if k != "taker"} for r in reversed(self.rows)
                if r["condition_id"] in conds and (r["taker"] or not taker_only))

    def books(self, tokens):
        self.booked += tokens
        return [{"asset_id": t, "bids": [{"price": str(b - .01), "size": "900"}, {"price": str(b), "size": str(n)}],
                 "asks": [{"price": str(a), "size": "50"}]} for t, (b, n, a) in self.bids.items() if t in tokens]


def model(tmp_path, up=2.0, down=-2.0, **meta):
    """A one-split model: the price will move `up` cents if the sharp bettor's net bet of the last hour is on outcome 0, and
    `down` cents if not."""
    trees = {"root": [0], "feature": [F.INPUTS.index("pos_1h"), -1, -1], "threshold": [0.0, 0, 0], "left": [1, 0, 0], "right": [2, 0, 0],
             "nan_left": [True, False, False], "value": [0.0, down, up]}
    path = tmp_path / "model.npz"
    np.savez_compressed(
        path, meta=json.dumps({"inputs": list(F.INPUTS), "sports": ["epl", "nba"], "made": "2026-12-26T09:00:00+00:00", "trades_to": NOW, **meta}),
        wallet=np.array([F.wallet_key(SHARP), F.wallet_key(MAKER)], np.uint64), usual=np.array([100.0, 40.0]), skill=np.array([1.5, 0.0]),
        b1=np.zeros(2), b2=np.zeros(2), sport_key=np.array([1], np.int64), sport_skill=np.array([2.5]),
        **{"tree_" + k: np.array(v) for k, v in trees.items()})
    return forecast.Model(path)


def quoted(world, cond, mid=0.50, minutes_ago=5.0, shares=800):
    """Both sides of a market trade a cent around `mid`: enough bet, and recently."""
    world.trade(minutes_ago + .5, cond, round(mid - .01, 3), shares, buy=False).trade(minutes_ago, cond, round(mid + .01, 3), shares)
    return world


# ---- the inputs -----------------------------------------------------------------------------------------------------------------

def test_the_normal_distribution():
    z = np.array([-3.0, -1.0, 0.0, 0.5, 2.0])
    p = [0.001349898, 0.158655254, 0.5, 0.691462461, 0.977249868]
    assert F.norm_cdf(z) == pytest.approx(p, abs=2e-7) and F.norm_ppf(p) == pytest.approx(z, abs=1e-6)


def game(ev, *rows, sport="nba"):
    return [{"ev": ev, "sport": sport, "mt": mt, "line": line, "o0": o0, "o1": o1, "leg": leg, "gs": NOW + 36000} for mt, line, o0, o1, leg in rows]


def test_how_a_games_markets_hang_together():
    M = F.describe(game("g", ("moneyline", None, "Nets", "Heat", None), ("spreads", -4.5, "Nets", "Heat", None),
                        ("spreads", -2.5, "Heat", "Nets", None), ("totals", 220.5, "Over", "Under", None)))
    assert M["kind"].tolist() == [1, 1, 1, 2] and M["dirn"].tolist() == [1, 1, -1, 0]
    assert M["side"].tolist() == [0, 4.5, -2.5, 220.5]        # what the Nets must win by, or the points
    M = F.describe(game("s", *(("moneyline", None, "Yes", "No", leg) for leg in (0, 1, 2)), sport="epl"))
    assert M["kind"].tolist() == [4, 4, 4] and M["dirn"].tolist() == [1, 0, -1] and set(M["grp"]) == {F.GROUPS.index("soccer")}
    M = F.describe(game("e", ("moneyline", None, "NAVI", "G2", None), ("map_handicap", -1.5, "G2", "NAVI", None),
                        ("totals", 2.5, "Over", "Under", None), ("child_moneyline", None, "NAVI", "G2", None), sport="cs2"))
    assert M["kind"].tolist() == [3] * 4 and M["curve"].tolist() == [0, 2, 3, 4]


def trades_of(M, rows, worth=None):
    """rows: (market, seconds ago, took, direction, usd, price of outcome 0, bettor); worth: bettor -> (skill, usual bet, b1, b2)."""
    rows = sorted(rows, key=lambda r: (r[0], -r[1]))
    c = list(zip(*rows))
    skill, usual, b1, b2 = np.array([(worth or {}).get(w, (1, 100, .5, 0)) for w in c[6]], float).T
    return F.Trades(len(M["gs"]), c[0], NOW - np.array(c[1]), c[2], c[3], c[4], c[5], c[6], skill, usual, b1, b2)


def test_quotes_come_from_the_resting_orders():
    M = F.describe(game("g", ("moneyline", None, "Nets", "Heat", None)))
    T = trades_of(M, [(0, 900, False, 1, 100, .48, 1), (0, 900, True, -1, 100, .48, 2), (0, 60, False, -1, 100, .51, 1), (0, 60, True, 1, 100, .51, 2)])
    bid, ask, tb, ta, at_ask = T.quotes(np.array([0, 0, 0]), np.array([NOW, NOW - 600, NOW - 2000]))
    # The bid traded 15 minutes ago is too old to stand beside the ask of a minute ago: it is put 2 cents below.
    assert (bid[0], ask[0], at_ask[0]) == (pytest.approx(.49), pytest.approx(.51), 1) and (tb[0], ta[0]) == (900, 60)
    assert (bid[1], ask[1]) == (pytest.approx(.48), pytest.approx(.50)) and np.isnan(bid[2])
    assert T.upto(np.array([0, 0]), np.array([NOW - 900, NOW - 901])).tolist() == [2, 0]      # a trade counts from its own second


def test_who_bet_and_how_much_it_means():
    ms = game("g", ("moneyline", None, "Nets", "Heat", None), ("spreads", -2.5, "Heat", "Nets", None), ("totals", 220.5, "Over", "Under", None))
    M = F.describe(ms)
    good, bad = 7, 8
    rows = [(0, 1800, True, 1, 100, .5, good), (0, 10800, True, 1, 200, .4, bad)]             # both back the Nets on the moneyline
    rows += [(i, 20000, False, d, 150, .5, 9) for i in (0, 1, 2) for d in (-1, 1)] + [(i, 20000, True, 1, 150, .5, 9) for i in (0, 1, 2)]
    X = F.inputs(M, trades_of(M, rows, {good: (2, 100, .4, .2), bad: (-1, 50, -.3, 0), 9: (0, 50, 0, 0)}), np.arange(3), np.full(3, NOW))
    # The good bettor holds one usual bet, worth 2 cents; the bad one 4 of theirs, of which 2 count, worth -1 each.
    assert X["pos_1h"][0] == X["pos_all"][0] == pytest.approx(np.log1p(2)) and X["pos_10m"][0] == 0
    assert X["neg_6h"][0] == pytest.approx(-np.log1p(2)) and X["neg_1h"][0] == 0
    assert X["w_1h"][0] == pytest.approx(.4 * .5) and X["w_all"][0] == pytest.approx(.4 * .5 - .3 * .8) and X["wn_1h"][0] == pytest.approx(.2 * .5)
    # For the spread, whose first outcome is the Heat, that flow is against; it says nothing about the total.
    assert X["xpos_1h"].tolist() == pytest.approx([0, -np.log1p(2), 0]) and X["xw_1h"].tolist() == pytest.approx([0, -.2, 0])
    assert X["volume"].tolist() == [450, 150, 150] and X["vw_1h"][0] == pytest.approx(100 * (.5 - X["mid"][0]))


def test_the_games_other_markets_imply_a_price():
    ms = game("g", ("moneyline", None, "Nets", "Heat", None), ("spreads", -4.5, "Nets", "Heat", None), ("spreads", -6.5, "Nets", "Heat", None))
    M = F.describe(ms)
    margin, sd = 6.0, F.MARGIN_SD["nba"]
    fair = [float(F.norm_cdf(margin / sd)), float(F.norm_cdf((margin - 4.5) / sd)), float(F.norm_cdf((margin - 6.5) / sd))]
    rows = [(i, s, took, d if not took else -d, 200, p + off, 3 + took)
            for i, p in enumerate((fair[0] - .05, *fair[1:])) for s, d, off in ((60, 1, -.01), (50, -1, .01)) for took in (False, True)]
    X = F.inputs(M, trades_of(M, rows), np.arange(3), np.full(3, NOW))
    # The moneyline is 5 cents under what both spreads say; each spread sees one market that agrees and one that doesn't.
    assert X["gap"][0] == pytest.approx(5, abs=.1) and X["nsib"].tolist() == [2, 2, 2]
    assert -5 < X["gap"][1] < 0 and X["implied"][0] == pytest.approx(fair[0], abs=.001)
    # Home, draw and away add up to 1.
    M = F.describe(game("s", *(("moneyline", None, "Yes", "No", leg) for leg in (0, 1, 2)), sport="epl"))
    rows = [(i, s, False, d, 200, p + off, 3) for i, p in enumerate((.50, .25, .22)) for s, d, off in ((60, 1, -.01), (50, -1, .01))]
    rows += [(i, 40, True, 1, 300, p, 4) for i, p in enumerate((.50, .25, .22))]
    assert F.inputs(M, trades_of(M, rows), np.arange(3), np.full(3, NOW))["implied"] == pytest.approx([.53, .28, .25], abs=1e-6)


def test_nothing_after_the_moment_changes_an_input():
    rng = np.random.default_rng(3)
    ms = game("g", ("moneyline", None, "Nets", "Heat", None), ("spreads", -4.5, "Nets", "Heat", None), ("totals", 220.5, "Over", "Under", None))
    M, rows = F.describe(ms), []
    for _ in range(400):
        i, ago, d, usd, p, w = int(rng.integers(3)), int(rng.integers(1, 90000)), int(rng.choice([-1, 1])), float(rng.gamma(2, 80)), .5, int(rng.integers(9))
        rows += [(i, ago, True, d, usd, p + .01 * d, w), (i, ago, False, -d, usd, p + .01 * d, 9)]
    at = NOW - 7200
    whole = F.inputs(M, trades_of(M, rows), np.arange(3), np.full(3, at))
    then = F.inputs(M, trades_of(M, [r for r in rows if NOW - r[1] <= at]), np.arange(3), np.full(3, at))
    for k in F.INPUTS:
        assert whole[k] == pytest.approx(then[k], abs=1e-6, nan_ok=True), k


# ---- the feeds ---------------------------------------------------------------------------------------------------------------------

def test_which_markets_are_read():
    w = World().market("m1").market("m2", "moneyline", ("Yes", "No"), "epl-che-ars-2026-12-27", line=None, groupItemThreshold="2")
    w.market("more", slug="epl-che-ars-2026-12-27-more-markets").market("table", slug="setkacup-a-b-2026-12-27", sport="setka")
    w.market("later", hours=60).market("under way", hours=-1).market("prop", "points")
    ms = {m["cond"]: m for m in forecast_feed.markets(w, NOW, NOW + 48 * 3600)}
    assert set(ms) == {"m1", "m2"}
    assert ms["m1"]["tokens"] == ["m1A", "m1B"] and ms["m1"]["o1"] == "Trail Blazers" and ms["m1"]["leg"] is None and ms["m1"]["pay0"] is None
    assert ms["m2"]["leg"] == 2 and ms["m2"]["line"] is None
    w.markets["m1"].update(closed=True, outcomePrices='["0", "1"]')
    assert [m["pay0"] for m in forecast_feed.markets(w, NOW, NOW + 48 * 3600, closed=(True,))] == [0.0]


@pytest.mark.parametrize("sport, kind, slug, read", [
    ("nba", "spreads", "nba-bkn-por-2026-12-27", True), ("epl", "moneyline", "epl-che-ars-2026-12-27", True),
    ("epl", "totals", "epl-che-ars-2026-12-27-more-markets", False), ("epl", "both_teams_to_score", "epl-che-ars-2026-12-27-more-markets", False),
    ("dota2", "moneyline", "dota2-a-b-2026-12-27-dh2", False), ("setkameua", "moneyline", "setkameua-a-b-2026-12-27", False),
    ("nba", "points", "nba-bkn-por-2026-12-27", False), ("nba", None, None, False)])
def test_the_kinds_of_market_it_reads(sport, kind, slug, read):
    assert forecast_feed.reads(sport, kind, slug) is read


def test_trades_are_read_in_order_with_who_took_the_price():
    w = World().market("m1").market("m2", hours=-1)
    w.trade(30, "m1", .50, 100, who=SHARP).trade(20, "m1", .47, 10, buy=False, side="B").trade(0, "m1", .9999, 5)
    w.trade(90, "m2", .30, 7).trade(10, "m2", .90, 7)          # the second one in play
    ms = [{"cond": c, "tokens": [c + "A", c + "B"], "gs": NOW + h * 3600} for c, h in (("m1", 10), ("m2", -1))]
    got = forecast_feed.trades(w, ms)
    # (market, time, took it, bought, outcome, price, shares, wallet); a price of almost 1 is left out.
    assert got == [(0, NOW - 1800, False, False, 0, .50, 100, MAKER), (0, NOW - 1800, True, True, 0, .50, 100, SHARP),
                   (0, NOW - 1200, False, True, 1, .47, 10, MAKER), (0, NOW - 1200, True, False, 1, .47, 10, CROWD),
                   (1, NOW - 5400, False, False, 0, .30, 7, MAKER), (1, NOW - 5400, True, True, 0, .30, 7, CROWD)]
    assert len(forecast_feed.trades(w, ms, until=NOW - 1500)) == 4


def test_a_bettor_who_takes_and_rests_in_one_transaction_is_told_apart():
    w = World().market("m1")
    same = {"condition_id": "m1", "token_id": "m1A", "proxy_wallet": SHARP, "side": "BUY", "price": .5, "size": 10, "timestamp": NOW - 60,
            "transaction_hash": "0x1"}
    w.rows = [{**same, "taker": False}, {**same, "taker": True}, {**same, "taker": False}]
    ms = [{"cond": "m1", "tokens": ["m1A", "m1B"], "gs": NOW + 3600}]
    assert sorted(t[2] for t in forecast_feed.trades(w, ms)) == [False, False, True]


# ---- a scan's calls --------------------------------------------------------------------------------------------------------------------

def test_the_call_on_each_side(tmp_path):
    w = quoted(World().market("m1").market("m2", line=-6.5).market("m3", slug="nba-lal-bos-2026-12-27"), "m1")
    w.trade(4, "m1", .51, 400, who=SHARP)                       # the sharp bettor takes outcome 0
    quoted(w, "m2").trade(4, "m2", .49, 400, buy=False, who=SHARP)       # and sells it here
    w.trade(300, "m3", .51, 100).trade(301, "m3", .49, 100, buy=False)     # under $300 bet, hours ago
    calls = forecast.work_out(w, model(tmp_path))
    a, b = calls.side("m1A"), calls.side("m1B")
    assert a["cents"] == 2 and b["cents"] == -2 and a["mid"] + b["mid"] == pytest.approx(1) and a["mid"] == pytest.approx(.50)
    assert calls.side("m2A")["cents"] == -2 and calls.side("m2B")["cents"] == 2
    assert a["quiet"] == pytest.approx(4, abs=.2) and a["volume"] == pytest.approx(800 * 1.0 + 400 * .51)
    m3 = calls.side("m3A")
    assert m3["cents"] is None and m3["volume"] == pytest.approx(100) and m3["quiet"] == pytest.approx(300, abs=.2)
    assert calls.side("elsewhere") is None


def test_a_bettor_counts_at_their_record_in_the_sport(tmp_path):
    m = model(tmp_path)
    skill, usual, b1, b2 = m.worth([SHARP, SHARP, MAKER, CROWD, "", "nonsense"], ["nba", "epl", "nba", "nba", "nba", "curling"])
    assert skill.tolist() == [2.5, 1.5, 0, 0, 0, 0] and usual.tolist() == [100, 100, 40, 50, 50, 50]


def test_a_model_from_other_inputs_or_too_old_is_not_used(tmp_path, monkeypatch):
    with pytest.raises(RuntimeError, match="other inputs"):
        model(tmp_path, inputs=["mid"])
    model(tmp_path, trades_to=NOW - 40 * 86400)
    monkeypatch.setenv("FORECAST_MODEL", str(tmp_path / "model.npz"))
    assert forecast.Scan(World()).get(30) is None                 # logged, and the scan goes on
    model(tmp_path)
    assert forecast.Scan(quoted(World().market("m1"), "m1")).get(30).side("m1A")["cents"] == -2


def test_a_scan_does_not_wait_forever(monkeypatch):
    monkeypatch.setattr(forecast, "fetch_model", lambda folder: time.sleep(3))
    assert forecast.Scan(World()).get(.1) is None


# ---- its say in the rules -----------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("call, code", [
    ({"cents": .3, "volume": 900, "quiet": 5}, None),
    ({"cents": 0.0, "volume": 900, "quiet": 49}, None),
    ({"cents": -.1, "volume": 900, "quiet": 5}, "call"),
    ({"cents": 2.0, "volume": 900, "quiet": 51}, "no_call"),       # too long since the game traded
    ({"cents": None, "volume": 120, "quiet": 5}, "no_call"),
    ({"cents": None, "volume": 900, "quiet": 5}, "no_call"),
    (None, "no_call"),
])
def test_what_stops_a_bet(call, code):
    got, why = forecast.check(call, PRM)
    assert got == code and (why is None) == (code is None)


def _world(up2_bettor_sells=True):
    """The rules' two sides (test_rules._setup) in the feeds: the sharp bettor is on the first line's Nets and, on the second,
    against them."""
    w = quoted(quoted(World().market("up").market("up2", line=-6.5), "up"), "up2").trade(4, "up", .51, 400, who=SHARP)
    if up2_bettor_sells:
        w.trade(4, "up2", .49, 400, buy=False, who=SHARP)
    return w


def test_switched_on_it_stops_the_bets_it_is_against(conn, tmp_path):
    _setup(conn)
    books = Books({"upA": 0.49, "up2A": 0.493})
    calls = forecast.work_out(_world(), model(tmp_path))
    out = rules.run(conn, books, News(False), calls)               # off: both are bets, and the calls are kept
    assert out["new_bets"] == 2
    x = {r["token_id"]: r for r in conn.execute("SELECT * FROM rule_extras")}
    assert (x["upA"]["call_cents"], x["up2A"]["call_cents"]) == (2, -2) and x["upA"]["call_at"] is not None
    assert x["upA"]["call_mid"] == pytest.approx(.5) and x["upA"]["call_quiet"] < 5

    conn.execute("TRUNCATE rule_picks, rule_extras")
    conn.execute("UPDATE model_params SET value = 1 WHERE key = 'rule_forecast'")
    conn.commit()
    out = rules.run(conn, books, News(False), calls)
    assert out["new_bets"] == 1 and out["skips_by_check"] == {"call": 1}
    b = conn.execute("SELECT * FROM rule_picks WHERE token_id = 'up2A'").fetchone()
    assert b["verdict"] == "SKIP" and b["stake"] == 0 and b["decided_by"] == "our forecast has the price at -2.0c by the start, needs 0 or more"
    # The call turns at a later scan: the skip becomes a bet, and the bet that is in stays.
    calls = forecast.work_out(_world().trade(1, "up2", .51, 2000, who=SHARP), model(tmp_path))
    assert rules.run(conn, books, News(False), calls)["new_bets"] == 1
    assert conn.execute("SELECT count(*) n FROM rule_picks WHERE verdict = 'BET'").fetchone()["n"] == 2
    assert conn.execute("SELECT call_cents FROM rule_extras WHERE token_id = 'up2A'").fetchone()["call_cents"] == 2


def test_without_a_forecast_the_rules_decide_alone(conn):
    _setup(conn)
    conn.execute("UPDATE model_params SET value = 1 WHERE key = 'rule_forecast'")
    conn.commit()
    out = rules.run(conn, Books({"upA": 0.49, "up2A": 0.493}), News(False), None)
    assert out["new_bets"] == 2
    assert all(r["decided_by"].endswith("; our forecast couldn't be read this scan") for r in conn.execute("SELECT decided_by FROM rule_picks"))
    assert all(r["call_at"] is None for r in conn.execute("SELECT call_at FROM rule_extras"))


def test_a_kind_of_market_it_does_not_read_is_decided_without_it(conn, tmp_path):
    """Neither line is in the forecast's feed. The first should be, so it has begun or hardly anything is bet on it: a SKIP. The
    second is in one of the events it never reads, where its silence says nothing: a BET, as without it."""
    _setup(conn)
    conn.execute("UPDATE model_params SET value = 1 WHERE key = 'rule_forecast'")
    conn.execute("UPDATE markets SET event_slug = event_slug || '-more-markets' WHERE condition_id = 'up2'")
    conn.commit()
    rules.run(conn, Books({"upA": 0.49, "up2A": 0.493}), News(False), forecast.work_out(World(), model(tmp_path)))
    got = {r["token_id"]: r for r in conn.execute("SELECT * FROM rule_picks JOIN rule_extras USING (token_id)")}
    assert (got["upA"]["verdict"], got["upA"]["check_code"]) == ("SKIP", "no_call")
    assert got["upA"]["decided_by"] == "no forecast: under $50 bet on this market so far, or its game has begun"
    assert got["up2A"]["verdict"] == "BET" and got["up2A"]["decided_by"] == "every check passed; our forecast doesn't read this kind of market"
    assert got["up2A"]["call_at"] is not None and got["up2A"]["call_cents"] is None
    conn.execute("UPDATE rule_picks SET filled = true, close_price = my_price")
    conn.commit()
    bets = {k: v["bets"] for k, v in forecast.record(conn).items()}
    assert bets["the rules' bets, no call"] == 1 and bets["the rules' bets, a kind it doesn't read"] == 1


# ---- its paper bets ----------------------------------------------------------------------------------------------------------------------------

def test_three_ways_of_filling():
    ts, price, shares = np.array([10, 20, 30, 40, 50]), np.array([.52, .49, .49, .49, .48]), np.array([900, 30, 100, 0, 5])
    # 100 shares are ahead of our $24.5 (50 shares) at 49c: the first 130 sold there aren't enough.
    assert forecast.fills(ts, price, shares, .49, 100, 24.5) == {"touch": 20, "queue": 50, "below": 50}
    assert forecast.fills(ts, price, shares, .49, 60, 24.5) == {"touch": 20, "queue": 30, "below": 50}
    assert forecast.fills(ts, price, shares, .50, 0, 50) == {"touch": 20, "queue": 20, "below": 20}      # traded through at once
    assert forecast.fills(ts[:1], price[:1], shares[:1], .49, 0, 50) == {"touch": None, "queue": None, "below": None}
    # A buyer lifting the ask at our price (nobody sold into the bids there) fills nothing.
    assert forecast.fills(ts[3:4], price[3:4], shares[3:4], .49, 0, 50)["touch"] is None


def test_only_sales_into_the_bids_can_fill_a_buy():
    w = World().market("m1").trade(9, "m1", .49, 10, buy=False).trade(8, "m1", .49, 20).trade(7, "m1", .51, 30, side="B").trade(6, "m1", .51, 40, side="B", buy=False)
    ms = [{"cond": "m1", "tokens": ["m1A", "m1B"], "gs": NOW + 3600}]
    tape = forecast.Tape(ms, forecast_feed.trades(w, ms))
    # Sold into the first outcome's bids: the 10, and the 30 of the other outcome that someone bought at 51c from a 49c bid here.
    ts, price, shares = tape.against(0, 0, NOW - 3600, NOW)
    assert (NOW - ts).tolist() == [540, 480, 420, 360] and price == pytest.approx([.49] * 4) and shares.tolist() == [10, 0, 30, 0]
    ts, price, shares = tape.against(0, 1, NOW - 500, NOW - 400)
    assert price == pytest.approx([.51] * 2) and shares.tolist() == [20, 0]


def side(token="m1A", cents=2.0, mid=.50, game="g1", **kw):
    return {"token_id": token, "event_slug": game, "cents": cents, "mid": mid, **kw}


def book(bid, n=500, ask=None):
    return {"bids": [{"price": str(bid), "size": str(n)}, {"price": str(bid - .02), "size": "9"}], "asks": [{"price": str(ask or bid + .02), "size": "9"}]}


def test_the_stake_the_game_cap_and_a_place_in_line():
    prm = dict(forecast.DEFAULTS)
    put, keep = forecast.orders([side()], {"m1A": book(.49)}, {}, {}, prm, NOW)
    # A quarter Kelly on $10,000 at 49c, worth 52c.
    assert not keep and put[0]["stake"] == int(2500 * .03 / .51) == 147 and (put[0]["bid"], put[0]["ahead"]) == (.49, 500)
    # The bid is up where the call leaves a $24 stake; nobody bids; the book is 12 cents wide.
    for b in (book(.515), {"bids": [], "asks": []}, book(.42, ask=.54)):
        assert forecast.orders([side()], {"m1A": b}, {}, {}, prm, NOW) == ([], [])
    # $400 of the game's $500 is taken: the first gets $100, the next one nothing.
    put, _ = forecast.orders([side(), side("m2A")], {"m1A": book(.49), "m2A": book(.49)}, {}, {"g1": 400.0}, prm, NOW)
    assert [(w["token_id"], w["stake"]) for w in put] == [("m1A", 100)]
    # A buy already at the best bid is left alone, whatever the stake would be now, and counts toward the cap.
    standing = {"m1A": {"order_price": .49, "order_stake": 450.0}}
    put, keep = forecast.orders([side(), side("m2A")], {"m1A": book(.49), "m2A": book(.49)}, standing, {}, prm, NOW)
    assert [w["token_id"] for w in keep] == ["m1A"] and [w["stake"] for w in put] == [50]
    put, keep = forecast.orders([side()], {"m1A": book(.48)}, standing, {}, prm, NOW)
    assert not keep and put[0]["bid"] == .48


def test_which_sides_it_wants(tmp_path):
    w = World().market("m1").market("soon", hours=2).market("ten", slug="atp-a-b-2026-12-27", kind="moneyline", line=None)
    w.market("quiet", slug="nba-lal-bos-2026-12-27")
    for cond, ago in (("m1", 5), ("soon", 5), ("ten", 5), ("quiet", 20)):
        quoted(w, cond, minutes_ago=ago).trade(ago - 1, cond, .51, 400, who=SHARP)
    calls = forecast.work_out(w, model(tmp_path))
    assert all(calls.side(c + "A")["cents"] == 2 for c in ("m1", "soon", "ten", "quiet"))
    want = forecast.wanted(calls, dict(forecast.DEFAULTS))
    assert [x["token_id"] for x in want] == ["m1A"] and want[0]["outcome"] == "Nets" and want[0]["mid"] == pytest.approx(.50)
    assert len(forecast.wanted(calls, dict(forecast.DEFAULTS, forecast_min_hours=0))) == 2
    assert forecast.wanted(calls, dict(forecast.DEFAULTS, forecast_min_cents=2.5)) == []


def _hour_later(conn):
    conn.execute("UPDATE forecast_bets SET order_at = order_at - interval '1 hour'")
    conn.commit()


def test_a_paper_bet_from_first_buy_to_result(conn, tmp_path):
    m, w = model(tmp_path), quoted(World().market("m1"), "m1", minutes_ago=70).trade(5, "m1", .51, 400, who=SHARP)
    w.bids = {"m1A": (.49, 500, .51)}
    row = lambda: conn.execute("SELECT * FROM forecast_bets").fetchone()  # noqa: E731
    out = forecast.paper(conn, w, forecast.work_out(w, m))
    assert (out["new"], out["moved"], out["left"], out["taken_off"]) == (1, 0, 0, 0) and w.booked == ["m1A"]
    r = row()
    assert (r["order_price"], r["order_ahead"], r["order_stake"], r["call_cents"]) == (.49, 500, 147, 2) and r["touch_at"] is None

    # An hour on: 10 shares were sold at our price. First in line it has filled; the buy keeps its place.
    _hour_later(conn)
    w.trade(30, "m1", .49, 10, buy=False).trade(4, "m1", .51, 10)
    out = forecast.paper(conn, w, forecast.work_out(w, m))
    assert out["filled"] == {"touch": 1} and out["left"] == 1
    r = row()
    assert int(r["touch_at"].timestamp()) == NOW - 1800 and (r["touch_price"], r["touch_stake"], r["scans"]) == (.49, 147, 2) and r["queue_at"] is None

    # 800 more are sold there, through the 500 that were ahead and our 300. The bid moves up, and the buy with it.
    _hour_later(conn)
    w.trade(20, "m1", .49, 800, buy=False).trade(3, "m1", .51, 10)
    w.bids = {"m1A": (.50, 200, .52)}
    out = forecast.paper(conn, w, forecast.work_out(w, m))
    assert out["filled"] == {"queue": 1} and out["moved"] == 1
    r = row()
    assert (r["queue_price"], r["below_at"], r["order_price"], r["order_ahead"], r["touch_price"]) == (.49, None, .50, 200, .49)

    # Then the price trades below it: filled for the last in line too, and there is nothing left to follow.
    _hour_later(conn)
    w.trade(10, "m1", .47, 50, buy=False).trade(2, "m1", .51, 10)
    out = forecast.paper(conn, w, forecast.work_out(w, m))
    assert out["filled"] == {"below": 1} and (out["new"], out["taken_off"]) == (0, 1)
    r = row()
    assert (r["below_price"], r["below_stake"], r["order_at"]) == (.50, r["order_stake"], None)

    # The game starts; the last midpoint is the close. Then Polymarket settles it.
    gs = datetime.fromtimestamp(NOW - 400, timezone.utc)
    w.markets["m1"]["gameStartTime"] = gs.isoformat()
    w.trade(9, "m1", .52, 50, buy=False).trade(8, "m1", .54, 50).trade(1, "m1", .90, 50)       # the last one in play
    conn.execute("UPDATE forecast_bets SET game_start = %s", (gs,))
    conn.commit()
    assert forecast.grade(conn, w) == {"open": 1, "closed": 1}
    assert row()["close_price"] == pytest.approx(.53) and row()["graded_at"] is None
    w.markets["m1"].update(closed=True, outcomePrices='["1", "0"]')
    assert forecast.grade(conn, w) == {"open": 1, "graded": 1}
    assert row()["payout"] == 1 and forecast.grade(conn, w) == {"open": 0}
    got = forecast.print_record(conn)
    a, b = got["its own bets, first in line"], got["its own bets, last in line"]
    assert a["bets"] == 1 and a["clv"] == pytest.approx(4) and a["pnl"] == pytest.approx(147 * (1 / .49 - 1)) and b["clv"] == pytest.approx(3)


def test_a_buy_comes_off_when_the_call_goes_or_the_forecast_fails(conn, tmp_path):
    m, w = model(tmp_path), _world()
    w.bids = {"upA": (.49, 500, .51), "up2B": (.49, 500, .51)}
    assert forecast.paper(conn, w, forecast.work_out(w, m))["new"] == 2
    w.trade(2, "up", .49, 3000, buy=False, who=SHARP)            # the sharp bettor turns round: the other side is wanted now
    w.bids["upB"] = (.49, 500, .51)
    out = forecast.paper(conn, w, forecast.work_out(w, m))
    assert (out["new"], out["left"], out["taken_off"]) == (1, 1, 1)
    out = forecast.paper(conn, w, None)
    assert out["taken_off"] == 2 and not conn.execute("SELECT 1 FROM forecast_bets WHERE order_at IS NOT NULL").fetchall()
    conn.execute("INSERT INTO model_params (key, value) VALUES ('forecast_bets', 0) ON CONFLICT (key) DO UPDATE SET value = 0")
    assert forecast.paper(conn, w, forecast.work_out(w, m))["new"] == 0


def test_a_game_moved_later_is_not_over(conn, tmp_path):
    w = _world()
    w.bids = {"upA": (.49, 500, .51)}
    forecast.paper(conn, w, forecast.work_out(w, model(tmp_path)))
    conn.execute("UPDATE forecast_bets SET game_start = now() - interval '1 hour'")
    conn.commit()
    assert forecast.grade(conn, w) == {"open": 1, "moved": 1}
    assert conn.execute("SELECT game_start > now() AS ahead, close_price FROM forecast_bets").fetchone() == {"ahead": True, "close_price": None}


def _bet_then_early(conn, tmp_path, began):
    """A paper buy put in five hours ago at 49c for a game ten hours away, which Polymarket now says began `began` hours ago. 10 shares
    were sold at 49c before that; the price fell through the buy after it."""
    m, w = model(tmp_path), quoted(World().market("m1"), "m1", minutes_ago=70).trade(5, "m1", .51, 400, who=SHARP)
    w.bids = {"m1A": (.49, 500, .51)}
    assert forecast.paper(conn, w, forecast.work_out(w, m))["new"] == 1
    conn.execute("UPDATE forecast_bets SET order_at = order_at - interval '5 hours', first_at = first_at - interval '5 hours'")
    conn.commit()
    w = World().market("m1", hours=-began).trade(began * 60 + 90, "m1", .49, 10, buy=False).trade(began * 60 + 60, "m1", .53, 10)
    w.trade(began * 60 + 50, "m1", .51, 10, buy=False).trade(began * 60 - 30, "m1", .30, 900, buy=False)
    return m, w


def test_a_buy_in_a_game_that_has_begun_stands_until_its_real_start(conn, tmp_path):
    m, w = _bet_then_early(conn, tmp_path, 2)
    out = forecast.paper(conn, w, forecast.work_out(w, m))
    assert out["taken_off"] == 0
    r = conn.execute("SELECT * FROM forecast_bets").fetchone()
    assert int(r["game_start"].timestamp()) == NOW - 7200 and r["order_at"] is not None and r["touch_at"] is None
    assert forecast.grade(conn, w) == {"open": 1, "filled touch": 1, "closed": 1}
    r = conn.execute("SELECT * FROM forecast_bets").fetchone()
    assert int(r["touch_at"].timestamp()) == NOW - 7200 - 5400 and r["below_at"] is None and r["close_price"] == pytest.approx(.52)


def test_what_was_read_in_play_is_read_again_at_the_real_start(conn, tmp_path):
    """The start we had passed before Polymarket corrected it: the buy was filled three ways and closed on prices in play."""
    m, w = _bet_then_early(conn, tmp_path, 2)
    conn.execute("""UPDATE forecast_bets SET game_start = now() - interval '10 minutes', close_price = .05, touch_at = now() - interval '1 hour',
                    touch_price = .49, touch_stake = 147, below_at = now() - interval '1 hour', below_price = .49, below_stake = 147""")
    conn.commit()
    assert forecast.grade(conn, w) == {"open": 1, "began early": 1, "filled touch": 1, "closed": 1}
    r = conn.execute("SELECT * FROM forecast_bets").fetchone()
    assert int(r["touch_at"].timestamp()) == NOW - 7200 - 5400 and r["close_price"] == pytest.approx(.52)
    assert (r["below_at"], r["below_price"], r["below_stake"]) == (None, None, None)


def test_the_record_follows_the_bets_it_stopped(conn, tmp_path):
    _setup(conn)
    conn.execute("UPDATE model_params SET value = 1 WHERE key = 'rule_forecast'")
    conn.commit()
    rules.run(conn, Books({"upA": 0.49, "up2A": 0.493}), News(False), forecast.work_out(_world(), model(tmp_path)))
    conn.execute("UPDATE rule_picks SET filled = true, close_price = my_price + .01, payout = 0")
    conn.commit()
    got = forecast.record(conn)
    assert {k: v["bets"] for k, v in got.items() if k.startswith("the rules'")} == {
        "the rules' bets, call for": 1, "the rules' bets, call against": 1, "the rules' bets, no call": 0, "the rules' bets, a kind it doesn't read": 0}
    assert got["the rules' bets, call against"]["clv"] == pytest.approx(1) and got["the rules' bets, call against"]["pnl"] < 0


# ---- in the scan -------------------------------------------------------------------------------------------------------------------------------

class Done:
    """A forecast that is ready (or failed, with None)."""
    def __init__(self, calls):
        self.calls = calls

    def get(self):
        return self.calls


def test_a_scan_logs_the_calls_and_bets_on_paper_without_an_alert(conn, tmp_path, monkeypatch):
    from sbmodel import discord
    _setup(conn)
    w, sent = _world(), []
    w.bids = {"upA": (.49, 500, .51), "up2B": (.49, 500, .51)}
    monkeypatch.setattr(discord, "send_new_bets", lambda c: sent.append(c.execute("SELECT count(*) n FROM forecast_bets").fetchone()["n"]) or {})

    class Both(Books):
        books = w.books
    client = Both({"upA": 0.49, "up2A": 0.493})
    out = dashboard._bets(conn, client, Done(forecast.work_out(w, model(tmp_path))))
    assert out["rules"]["new_bets"] == 2 and out["forecast"]["new"] == 2 and sent == [0]      # the alerts go first
    # Without its tables (they come with the first nightly after the update) the rules' bets go in all the same.
    conn.execute("TRUNCATE rule_picks, rule_extras; DROP TABLE forecast_bets; ALTER TABLE rule_extras DROP COLUMN call_cents")
    conn.commit()
    monkeypatch.setattr(discord, "send_new_bets", lambda c: {})
    out = dashboard._bets(conn, client, Done(forecast.work_out(w, model(tmp_path))))
    assert out["rules"]["new_bets"] == 2 and "error" in out["forecast"]
    assert dashboard._bets(conn, client, None).keys() == {"rules", "discord"}
