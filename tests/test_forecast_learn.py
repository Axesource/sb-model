"""The weekly refit of our own price forecast (sbmodel/forecast_learn.py) and the store of trades it learns from
(forecast_store.py). Skipped without requirements-learn.txt."""
import shutil
import time
from types import SimpleNamespace

import numpy as np
import pytest

duckdb, lgb = pytest.importorskip("duckdb"), pytest.importorskip("lightgbm")
pd = pytest.importorskip("pandas")

from test_forecast import CROWD, MAKER, SHARP, World  # noqa: E402

from sbmodel import forecast, forecast_learn, forecast_store  # noqa: E402
from sbmodel import forecast_inputs as F  # noqa: E402

NOW = int(time.time()) // 3600 * 3600
DAY = 86400


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """forecast.py and forecast_store.py read the time as 45 minutes past NOW, and World sets its starts and trades from then, so it
    doesn't matter how long after loading this file a test runs. Not on the hour, as the store has to round it down."""
    for module in (forecast, forecast_store):
        monkeypatch.setattr(module, "time", SimpleNamespace(time=lambda: NOW + 2700.5))
    monkeypatch.setattr("test_forecast.NOW", NOW + 2700)


@pytest.fixture()
def store(tmp_path):
    """70 days of games, 6 a day, one market each. The price drifts 5 cents, one way or the other, over the last 20 hours, and
    the sharp bettor (number 1) is on the right side just before it does. Bettor 2 takes the wrong side of it, 3 does as they
    please, and 4 is resting on the other side of every trade. Bettor 5 only ever bet on one game."""
    rng = np.random.default_rng(5)
    markets, trades = [], []
    for k in range(70 * 6):
        gs, way, p = NOW - 70 * DAY + k * 4 * 3600, int(rng.choice([-1, 1])), float(rng.uniform(.35, .65))
        markets.append((k, f"c{k}", f"nba-a-b-{k}", "nba" if k % 3 else "nhl", "spreads", -4.5, "Nets", "Heat", None, gs, float(way > 0)))
        times = np.sort(rng.integers(gs - 30 * 3600, gs - 60, 70))
        who = rng.choice([1, 2, 3], 70, p=[.15, .15, .7])
        if k == 200:
            who[30] = 5
        for n, (ts, w) in enumerate(zip(times, who)):
            mid = p + way * .05 * np.clip((ts - gs) / 72000 + 1, 0, 1)
            d = way if w == 1 else -way if w == 2 else int(rng.choice([-1, 1]))
            for resting in (True, False):
                side = -d if resting else d                       # +1: on the Nets, as a buy of them or a sale of the Heat
                trades.append((k, int(ts) * 1000 + 2 * n + (not resting), int(ts), 4 if resting else int(w), not resting, side > 0, 0,
                               round(mid + .01 * d, 3), float(rng.uniform(40, 160))))
    con, folder = duckdb.connect(), tmp_path / "store"
    folder.mkdir()
    con.execute(f"CREATE TABLE m ({forecast_store.MARKET_COLS}); CREATE TABLE t ({forecast_store.TRADE_COLS}); CREATE TABLE w ({forecast_store.WALLET_COLS})")
    con.executemany("INSERT INTO m VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", markets)
    df = pd.DataFrame(trades)  # noqa: F841
    con.execute("INSERT INTO t SELECT * FROM df")
    con.executemany("INSERT INTO w VALUES (?, ?)", [(1, SHARP), (2, "0x" + "22" * 20), (3, CROWD), (4, MAKER), (5, "0x" + "55" * 20)])
    for name, table, order in (("markets", "m", "mid"), ("trades", "t", "mid, seq"), ("wallets", "w", "w")):
        forecast_store.write(con, table, folder / f"{name}-{NOW - DAY}.parquet", order)
    return folder


@pytest.fixture()
def small(monkeypatch):
    """Settings for a store this small."""
    for k, v in (("LEARN_DAYS", 50), ("SKILL_DAYS", 30), ("JOINT_DAYS", 7), ("JOINT_RIDGE", 5.0), ("ROUNDS", 60), ("SHARE", 1.0), ("CHECK_MARKETS", 10)):
        monkeypatch.setattr(forecast_learn, k, v)
    monkeypatch.setattr(forecast_learn, "TREES", {**forecast_learn.TREES, "min_child_samples": 50, "num_leaves": 8})


def test_a_refit_from_trades_to_calls(store, small):
    path, meta = forecast_learn.learn(store, now=NOW)
    assert forecast_store.newest_model([path.name]) == path.name and NOW - 60 <= forecast_store.model_time(path.name) + 3600
    assert meta["trades_to"] <= NOW and meta["week"]["markets"] > 10 and forecast_learn.came_out(meta["week"])
    m = forecast.Model(path)
    # Each bettor's figures sit at their own address: the sharp one's record is good, the wrong-side one's bad.
    skill, usual, b1, b2 = m.worth([SHARP, "0x" + "22" * 20, MAKER], ["nba"] * 3)
    assert skill[0] > .5 and skill[1] < -.5 and b1[0] > 0 > b1[1]
    h = forecast_learn.History(store, since=NOW - 80 * DAY, until=NOW)
    forecast_learn.positions(h)
    s = forecast_learn.Skill(h, NOW)
    for sport in ("nba", "nhl"):
        assert m.worth([SHARP, "0x" + "22" * 20], [sport] * 2)[0] == pytest.approx(s.of(np.array([1, 2]), h.sports.index(sport)))
    assert m.worth([SHARP], ["nhl"])[0] != pytest.approx(skill[0]) and usual[0] == pytest.approx(s.usual[1])
    assert 500 < usual[0] < 2000 and m.worth(["0x" + "55" * 20], ["nba"])[1][0] == F.USUAL_BET      # one bet is no record
    # The sharp bettor takes a side of a game that starts in 15 hours: its price will go that way.
    w = World().market("m1", hours=15).market("m2", hours=15, slug="nba-lal-bos-2026-12-27")
    for c in ("m1", "m2"):
        for ago in range(300, 0, -20):
            w.trade(ago, c, .49, 90, buy=False).trade(ago - 5, c, .51, 90)
    for ago in (170, 90, 12):
        w.trade(ago, "m1", .51, 200, who=SHARP).trade(ago, "m2", .49, 200, buy=False, who=SHARP)
    calls = forecast.work_out(w, m)
    assert calls.side("m1A")["cents"] > 1 and calls.side("m2A")["cents"] < -1


def test_a_refit_uses_nothing_from_the_future(store, small):
    """The same week's tables, with the games after it in the store and without them."""
    at = NOW - 20 * DAY
    out = []
    for until in (NOW, at):
        h = forecast_learn.History(store, since=NOW - 80 * DAY, until=until)
        forecast_learn.positions(h)
        s = forecast_learn.Skill(h, at)
        rows, A = forecast_learn.joint_rows(h, s.usual[h.w])
        out.append((s.of(np.array([1, 2, 3]), h.sports.index("nba")), s.usual[1:5], forecast_learn.joint_fit(rows, A, at)))
    for a, b in zip(*out):
        assert a == pytest.approx(b, abs=1e-5)


def test_the_trees_walk_as_lightgbm_does():
    rng = np.random.default_rng(1)
    x = rng.normal(size=(4000, 5)).astype(np.float32)
    y = np.where(x[:, 0] > .3, 2, -1) + x[:, 1] * (x[:, 2] > 0) + rng.normal(size=4000)
    x[rng.random(4000) < .3, 0] = np.nan                         # an input with gaps, one that is often zero
    x[rng.random(4000) < .5, 3] = 0
    b = lgb.train({"objective": "regression", "num_leaves": 15, "verbosity": -1, "seed": 1}, lgb.Dataset(x, y), 40)
    trees = forecast_learn.flatten(b)
    new = rng.normal(size=(500, 5)).astype(np.float32)
    new[::3, 0], new[::4, 1] = np.nan, np.nan                    # gaps where it saw none, too
    assert F.predict(trees, new) == pytest.approx(b.predict(new), abs=1e-9)


def test_a_week_that_did_not_come_out_is_not_published(monkeypatch, tmp_path):
    assert forecast_learn.came_out({"markets": 1800, "said": 1.3, "moved": .7}) and not forecast_learn.came_out({"markets": 1800, "said": 1.3, "moved": .6})
    assert forecast_learn.came_out({"markets": 0}) and forecast_learn.came_out({"markets": 50, "said": 1.3, "moved": -1})
    release, path = FakeRelease({}), tmp_path / "model-20261226T000000Z.npz"
    path.write_bytes(b"x")
    monkeypatch.setattr(forecast_store, "refresh", lambda store, force: release)
    for moved, there in ((.2, []), (1.2, [path.name])):
        monkeypatch.setattr(forecast_learn, "learn", lambda s, moved=moved: (path, {"week": {"markets": 900, "said": 1.3, "moved": moved}}))
        if there:
            forecast_learn.main([])
        else:
            with pytest.raises(SystemExit, match="not published"):
                forecast_learn.main([])
        assert list(release.files) == there


# ---- the store ------------------------------------------------------------------------------------------------------------------------

class FakeRelease:
    """A release whose files are on disk. files: name -> path."""
    def __init__(self, files):
        self.files, self.got = files, []

    def assets(self):
        return {n: {"name": n} for n in self.files}

    def download(self, asset, path):
        self.got.append(asset["name"])
        return shutil.copy(self.files[asset["name"]], path)

    def upload(self, path, name=None, replace=True):
        assert not replace and path.name not in self.files
        self.files[path.name] = path


def test_a_refit_adds_the_games_since_the_last_one(store, tmp_path, monkeypatch):
    end = NOW - DAY
    stray = tmp_path / "stray"
    stray.write_bytes(b"a part whose run died before its markets went up")
    release = FakeRelease({**{p.name: p for p in store.iterdir()}, f"trades-{end + 50}.parquet": stray})
    w = World().market("n1", hours=-10, closed=True, outcomePrices='["1", "0"]')
    w.market("n2", hours=-2).market("c410", hours=-12, closed=True)
    # Read: the first game. Not yet: a game of two hours ago. Already there: a game that was moved.
    ago = 10 * 60                                                # the first game began this many minutes ago
    w.trade(ago + 60, "n1", .50, 100, who=SHARP).trade(ago + 30, "n1", .49, 100, buy=False, who="0x" + "ee" * 20).trade(ago - 30, "n1", .8, 5)
    w.trade(ago + 60, "c410", .50, 100)
    monkeypatch.setattr(forecast_store, "Release", lambda tag: release)
    monkeypatch.setattr(forecast_store, "PolymarketClient", lambda: w)
    folder = tmp_path / "here"
    assert forecast_store.refresh(folder) is release
    new = NOW - 6 * 3600
    assert f"trades-{end + 50}.parquet" not in release.got and list(release.files)[-3:] == [f"{k}-{new}.parquet" for k in ("wallets", "trades", "markets")]
    c = duckdb.connect()
    read = lambda q: c.execute(q.format(f"{folder}/", new)).fetchall()  # noqa: E731
    assert read("SELECT mid, cond, ev, line, pay0 FROM '{0}markets-{1}.parquet'") == [(420, "n1", "nba-bkn-por-2026-12-27", -4.5, 1.0)]
    assert read("SELECT * FROM '{0}wallets-{1}.parquet'") == [(6, "0x" + "ee" * 20)]
    assert read("SELECT mid, w, tk, buy, oi, round(px::double, 2), round(usd) FROM '{0}trades-{1}.parquet' ORDER BY seq") == [
        (420, 4, False, False, 0, .5, 50), (420, 1, True, True, 0, .5, 50), (420, 4, False, True, 0, .49, 49), (420, 6, True, False, 0, .49, 49)]
    h = forecast_learn.History(folder)
    assert h.n == 421 and h.m.set_index("cond").pay0["n1"] == 1

    # A fresh model: nothing to do, unless it is forced.
    release.files[f"model-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime(NOW))}.npz"] = stray
    n = len(release.files)
    assert forecast_store.refresh(folder) is None and len(release.files) == n
    assert forecast_store.refresh(folder, force=True) is release and len(release.files) == n      # the store has it all


def test_a_forced_refit_with_no_new_games(store, tmp_path, monkeypatch):
    release = FakeRelease({p.name: p for p in store.iterdir()})
    n = len(release.files)
    monkeypatch.setattr(forecast_store, "Release", lambda tag: release)
    monkeypatch.setattr(forecast_store, "PolymarketClient", World)      # it has no markets
    assert forecast_store.refresh(tmp_path / "here", force=True) is release and len(release.files) == n


def test_an_empty_release_asks_for_the_seed(monkeypatch, tmp_path):
    monkeypatch.setattr(forecast_store, "Release", lambda tag: FakeRelease({}))
    with pytest.raises(RuntimeError, match="seed"):
        forecast_store.refresh(tmp_path / "s")
