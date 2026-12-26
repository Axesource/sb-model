"""Refit our own price forecast (sbmodel/forecast.py) from every pre-game trade on Polymarket's sports games.

    python -m sbmodel.forecast_learn [--store DIR] [--force]

Needs requirements-learn.txt (the live scan needs only numpy). It runs once a week (.github/workflows/learn.yml), or when
asked. The trades are on the repository's `forecast` release, to which each refit first adds the games played since the last
one (sbmodel/forecast_store.py). The result, model-<made>.npz, goes there too:

  wallets   for each bettor whose record or weight says something: their usual bet; their skill, the closing-line value in
            cents a copier of them would have got, 10 minutes after their first buy, over the last 90 days, shrunk toward
            zero by 180 bets (and by sport, shrunk toward their overall figure by 120); and their two joint weights.
  joint     one ridge regression over every bettor at once: how the price moved to the close when they were in a market, by
            their position (in units of their usual bet, squashed to -1 to 1) and by what they added in the last 3 hours.
  trees     300 small trees (LightGBM) from forecast_inputs.INPUTS to the move from the midpoint to the last midpoint
            before the start, in cents, learned on a snapshot every 10 minutes of the last two days before each game.

Nothing a snapshot uses comes from its future: the skill table is made anew each week and the joint weights every two weeks,
from games that had started by then, and each trade counts at what its bettor was worth the week it was made.

Before a model is published, the same trees learned without the last week's games are tried on them (check). If their calls of
a cent or more didn't come out, something is wrong with the new trades or the method: nothing is published, the run fails, and
the live scan stays with the model it has. The study behind all this, and what it found, is in research/calls.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from . import forecast_inputs as F

log = logging.getLogger(__name__)

DAY, WEEK = 86400, 604800
STEP, AHEAD = 600, 48 * 3600       # a snapshot every 10 minutes, over the last 48 hours before the start
SKILL_DAYS, SKILL_K, SPORT_K = 90, 180.0, 120.0
JOINT_DAYS, JOINT_RIDGE = 14, 1000.0
JOINT_HOURS = (36, 24, 12, 6, 3, 1.5, .5)
LEARN_DAYS = 160                   # games this far back teach the trees (and 90 days before them, the bettors)
MIN_VOLUME = 300                   # dollars bet on a market before it gets a forecast
CHECK_MARKETS = 200                # markets with a call last week, before the check on them counts
TREES = dict(objective="regression", learning_rate=.04, num_leaves=40, min_child_samples=1500, feature_fraction=.4,
             bagging_fraction=.5, bagging_freq=1, lambda_l2=100, verbosity=-1, max_bin=127, seed=1)
ROUNDS, SHARE = 300, .35
PART_ROWS = 100_000                # snapshots worked out at a time


# ---- the trades ------------------------------------------------------------------------------------------------------------

def connect(tmp: str | None = None):
    import duckdb
    c = duckdb.connect()
    c.execute(f"SET threads={os.cpu_count() or 4}; SET memory_limit='{os.environ.get('LEARN_MEMORY', '9GB')}'; "
              "SET preserve_insertion_order=false")
    if tmp:
        c.execute(f"SET temp_directory='{tmp}'")
    return c


class History:
    """The store in memory. m: the markets as columns, sorted by game (r is a market's row); and one array a column for the
    trades, sorted by market and then in the order they happened."""

    def __init__(self, store: Path, since: int = 0, until: int = 2 ** 40):
        c = self.con = connect(str(store))
        c.execute(f"""CREATE TABLE m AS SELECT *, (row_number() OVER (ORDER BY ev, mid) - 1)::int r FROM read_parquet('{store}/markets-*.parquet')
                      WHERE gs >= {since} AND gs < {until} AND sport NOT LIKE 'setka%'""")
        c.execute(f"""CREATE TABLE f AS SELECT m.r, t.seq, t.ts, t.w, t.tk, t.buy, t.oi, t.px, t.usd, m.gs, m.sport,
                             (CASE WHEN t.oi = 0 THEN t.px ELSE 1 - t.px END)::float p0,
                             (CASE WHEN t.buy = (t.oi = 0) THEN 1 ELSE -1 END)::tinyint d
                      FROM read_parquet('{store}/trades-*.parquet') t JOIN m USING (mid) WHERE t.ts < m.gs""")
        self.m = c.execute("SELECT * FROM m ORDER BY r").df()
        a = c.execute("SELECT r, ts, w, tk, d, usd, p0 FROM f ORDER BY r, seq").fetchnumpy()
        self.r, self.ts, self.w = a["r"].astype(np.int64), a["ts"].astype(np.int64), a["w"].astype(np.int64)
        self.tk, self.d, self.usd, self.p0 = a["tk"].astype(bool), a["d"].astype(np.int8), a["usd"], a["p0"]
        self.n, self.n_wallets = len(self.m), int(self.w.max()) + 1
        self.gs = self.m.gs.to_numpy(np.int64)
        self.sport = self.m.sport.astype("category").cat
        self.sports = list(self.sport.categories)
        assert len(self.sports) <= F.SPORTS_AT_MOST
        self.sport = self.sport.codes.to_numpy(np.int64)
        cols = self.m[["ev", "sport", "mt", "line", "o0", "o1", "leg", "gs"]].astype(object)
        self.M = F.describe(cols.where(cols.notna(), None).to_dict("records"))
        # The last midpoint before the start, the price every forecast is measured against.
        self.quotes = F.Trades(self.n, self.r, self.ts, self.tk, self.d, self.usd, self.p0)
        b, a_, *_ = self.quotes.quotes(np.arange(self.n), self.gs - 1)
        self.close = (a_ + b) / 2


# ---- what each bettor is worth ----------------------------------------------------------------------------------------------

def positions(h: History) -> None:
    """Table p: each bettor's buys of one side of a market, with the closing-line value a copier would have got (lc, in cents):
    from the price 10 minutes after their first buy to the average price of the last 15 minutes. Left out, as the tracker
    does: bets mostly sold again, prices far from the market, 97 cents or more, and refunds."""
    c = h.con
    c.execute("""CREATE TABLE px AS SELECT r, ts, arg_max(p0, seq) p0 FROM f WHERE NOT tk GROUP BY r, ts""")
    c.execute("""CREATE TABLE cl AS WITH a AS (SELECT r, arg_max(p0, seq) FILTER (WHERE d > 0) b, arg_max(p0, seq) FILTER (WHERE d < 0) a,
                        arg_max(p0, seq) l, sum(p0 * usd) FILTER (WHERE ts >= gs - 900) / sum(usd) FILTER (WHERE ts >= gs - 900) vw
                        FROM f WHERE NOT tk GROUP BY r)
                 SELECT r, coalesce(vw, CASE WHEN a > b AND a - b < .08 THEN (a + b) / 2 ELSE l END) c FROM a""")
    c.execute("""CREATE TABLE p AS WITH a AS (SELECT w, r, oi, any_value(gs) gs, any_value(sport) sport, sum(usd) FILTER (WHERE buy) bu,
                        sum(usd / px) FILTER (WHERE buy) bs, coalesce(sum(usd / px) FILTER (WHERE NOT buy), 0) ss, min(ts) FILTER (WHERE buy) t1
                        FROM f GROUP BY w, r, oi HAVING sum(usd) FILTER (WHERE buy) >= 5),
                 b AS (SELECT a.*, CASE WHEN oi = 0 THEN px.p0 ELSE 1 - px.p0 END lag FROM a ASOF JOIN px
                       ON a.r = px.r AND px.ts <= least(a.t1 + 600, a.gs - 1))
                 SELECT b.w, b.gs, b.sport, b.bu, 100 * ((CASE WHEN oi = 0 THEN cl.c ELSE 1 - cl.c END) - lag) lc
                 FROM b JOIN cl USING (r) JOIN m USING (r)
                 WHERE ss <= .5 * bs AND abs(bu / bs - lag) < .25 AND bu / bs < .97 AND m.pay0 IS DISTINCT FROM .5""")
    c.execute("DROP TABLE f; DROP TABLE px; DROP TABLE cl")        # only p is read from here on


class Skill:
    """What each bettor was worth at one moment: arrays by wallet, and by wallet and sport for those with a record there."""

    def __init__(self, h: History, at: int):
        past = f"gs >= {at - SKILL_DAYS * DAY} AND gs < {at - 6 * 3600}"
        d = h.con.execute(f"""SELECT w, avg(lc) * count(*) / (count(*) + {SKILL_K}) s, median(bu) usual FROM p WHERE {past}
                              GROUP BY w HAVING count(*) >= 5""").fetchnumpy()
        self.known = np.asarray(d["w"], np.int64)
        self.all, self.usual = np.zeros(h.n_wallets, np.float32), np.full(h.n_wallets, F.USUAL_BET, np.float32)
        self.all[self.known], self.usual[self.known] = d["s"], d["usual"]
        d = h.con.execute(f"SELECT w, sport, count(*) n, sum(lc) t FROM p WHERE {past} GROUP BY w, sport HAVING count(*) >= 5").df()
        w, code = d.w.to_numpy(np.int64), d.sport.map({s: i for i, s in enumerate(h.sports)}).to_numpy(np.int64)
        key = w * F.SPORTS_AT_MOST + code
        o = np.argsort(key)
        self.key = key[o]
        self.sport = ((d.t.to_numpy() + SPORT_K * self.all[w]) / (d.n.to_numpy() + SPORT_K)).astype(np.float32)[o]

    def of(self, w, sport):
        k = np.asarray(w, np.int64) * F.SPORTS_AT_MOST + sport
        j = np.minimum(np.searchsorted(self.key, k), max(len(self.key) - 1, 0))
        return np.where(self.key[j] == k, self.sport[j], self.all[w]) if len(self.key) else self.all[w]


# ---- one weight a bettor, all fitted together --------------------------------------------------------------------------------

def joint_rows(h: History, usual):
    """The regression's rows: each market at seven times before its start, if both sides had traded in the last 4 hours. usual:
    each trade's bettor's usual bet, as known then. Returns (rows, matrix)."""
    import scipy.sparse as sp
    o = F.by_bettor(h.r, h.w)
    r, w, ts = h.r[o], h.w[o], h.ts[o]
    after, usual = F.running_net(h.r, h.w, h.d * h.usd.astype(float), o)[1][o], np.maximum(usual[o], 10)
    new = np.r_[True, (np.diff(r) != 0) | (np.diff(w) != 0)]
    group = np.cumsum(new) - 1                                      # one bettor in one market
    first = np.flatnonzero(new)
    last = np.r_[~((np.diff(r) == 0) & (np.diff(w) == 0)), True]    # their last trade there
    following = np.r_[ts[1:], 0]
    volume = h.quotes.sums["v"][np.r_[h.quotes.lo[1:], len(h.r)]] - h.quotes.sums["v"][h.quotes.lo]
    markets = np.arange(h.n)

    def held(at):
        """Each group's squashed position at time `at` (by market)."""
        t = at[r]
        i = np.flatnonzero((ts <= t) & (last | (following > t)))
        x = np.zeros(len(first), np.float32)
        x[group[i]] = after[i] / (np.abs(after[i]) + usual[i])
        return x
    rows, parts = [], []
    for hours in JOINT_HOURS:
        t = (h.gs - hours * 3600).astype(np.int64)
        b, a, tb, ta, _ = h.quotes.quotes(markets, t)
        mid = (a + b) / 2
        with np.errstate(invalid="ignore"):
            ok = (tb < 14400) & (ta < 14400) & (a - b < .08) & (mid > .04) & (mid < .96) & (volume >= MIN_VOLUME) & np.isfinite(h.close)
        x = held(t)
        dx = x - held(t - 10800)
        i = np.flatnonzero(ok[r[first]] & ((np.abs(x) > .02) | (np.abs(dx) > .02)))
        k = np.flatnonzero(ok)
        place = np.full(h.n, -1)
        place[k] = np.arange(len(k))
        market, bettor = r[first[i]], w[first[i]]
        rows.append((k, t[k], np.clip(100 * (h.close[k] - mid[k]), -12, 12)))
        parts.append(sp.csr_matrix((np.r_[x[i], dx[i]], (np.tile(place[market], 2), np.r_[bettor, bettor + h.n_wallets])),
                                   shape=(len(k), 2 * h.n_wallets)))
    m, t, y = (np.concatenate([q[j] for q in rows]) for j in range(3))
    A = sp.vstack(parts, "csr")
    return {"m": m, "t": t, "y": y, "gs": h.gs[m], "w": 1 / np.sqrt(np.bincount(m, minlength=h.n)[m]),
            "g": h.sport[m] * len(F.TYPES) + h.M["mt"][m]}, A


def joint_fit(rows: dict, A, before: int, steps: int = 40) -> np.ndarray:
    """Ridge weights (a pair for each bettor) from the markets started 6 hours or more before `before`; each sport and bet
    type's mean move is taken out first. Solved by conjugate gradients."""
    import scipy.sparse as sp
    tr = np.flatnonzero(rows["gs"] < before - 6 * 3600)
    if not len(tr):
        return np.zeros(A.shape[1], np.float32)
    g, y = rows["g"][tr], rows["y"][tr]
    n = np.maximum(np.bincount(g), 1)
    s = np.sqrt(rows["w"][tr])
    X = (sp.diags(s.astype(np.float32)) @ A[tr]).tocsr()
    Xt = X.T.tocsr()
    b = Xt @ ((y - (np.bincount(g, y) / n)[g]) * s)
    scale = np.asarray(X.multiply(X).sum(0)).ravel() + JOINT_RIDGE
    x, r = np.zeros(len(b)), b
    z = r / scale
    p, rz = z.copy(), r @ z
    start = rz
    for _ in range(steps):
        q = Xt @ (X @ p) + JOINT_RIDGE * p
        a = rz / (p @ q)
        x += a * p
        r = r - a * q
        z = r / scale
        new = r @ z
        if new < 1e-7 * start:
            break
        p, rz = z + new / rz * p, new
    return x.astype(np.float32)


# ---- the snapshots -----------------------------------------------------------------------------------------------------------

def snapshots(h: History, since: int) -> tuple[np.ndarray, np.ndarray]:
    """(market, time): every 10 minutes, each traded market of a game in which something traded in the 10 minutes before, from
    48 hours to 10 minutes before the start."""
    ev = h.M["ev"]                                                 # games are contiguous: h.m is sorted by game
    first, count = np.unique(ev, return_index=True, return_counts=True)[1:]
    latest = np.maximum.reduceat(h.gs, first)
    t = (h.ts // STEP + 1) * STEP
    e = ev[h.r]
    keep = (t >= np.maximum(since, (latest[e] - AHEAD) // STEP * STEP)) & (t <= latest[e] - STEP)
    pair = np.unique(e[keep] * F._KEY + t[keep])
    e, t = pair // F._KEY, pair % F._KEY
    mi = np.repeat(first[e], count[e]) + np.arange(count[e].sum()) - np.repeat(np.cumsum(count[e]) - count[e], count[e])
    t = np.repeat(t, count[e])
    lo = h.quotes.lo
    opened = np.where(lo < np.r_[lo[1:], len(h.r)], h.ts[np.minimum(lo, len(h.r) - 1)], 2 ** 40)
    ok = (t > opened[mi]) & (t <= h.gs[mi] - STEP)
    mi, t = mi[ok], t[ok]
    ok = h.quotes.since("v", mi, h.quotes.upto(mi, t), lo[mi]) >= F.MIN_SIBLING_USD
    return mi[ok], t[ok]


def table(h: History, mi, t, worth, workers: int | None = None) -> dict:
    """The inputs of every snapshot that gets a forecast: x (rows by INPUTS), mi, t, bid, ask."""
    o = np.lexsort((t, h.M["ev"][mi]))
    mi, t = mi[o], t[o]
    ev, workers = h.M["ev"][mi], workers or os.cpu_count() or 4

    def part(a: int, b: int):
        """The snapshots a to b, which are of whole games: their markets, those markets' trades, their inputs."""
        m0, m1 = mi[a:b].min(), mi[a:b].max() + 1
        i, j = np.searchsorted(h.r, [m0, m1])
        T = F.Trades(m1 - m0, h.r[i:j] - m0, h.ts[i:j], h.tk[i:j], h.d[i:j], h.usd[i:j], h.p0[i:j], h.w[i:j], *(v[i:j] for v in worth))
        X = F.inputs({k: v[m0:m1] for k, v in h.M.items()}, T, mi[a:b] - m0, t[a:b])
        ok = F.usable(X) & (X["volume"] >= MIN_VOLUME)
        return (np.column_stack([X[k][ok] for k in F.INPUTS]), mi[a:b][ok], t[a:b][ok], X["bid"][ok].astype(np.float32),
                X["ask"][ok].astype(np.float32))
    cuts = np.unique(np.searchsorted(ev, ev[np.arange(0, len(mi), PART_ROWS)]))        # about this many at a time
    with ThreadPoolExecutor(workers) as pool:                      # numpy lets go of the interpreter in its long loops
        parts = list(pool.map(part, cuts, np.r_[cuts[1:], len(mi)]))
    return {k: np.concatenate([p[j] for p in parts]) for j, k in enumerate(("x", "mi", "t", "bid", "ask"))}


# ---- the trees ---------------------------------------------------------------------------------------------------------------

def target(h: History, D: dict) -> np.ndarray:
    return np.clip(100 * (h.close[D["mi"]] - (D["bid"].astype(float) + D["ask"]) / 2), -12, 12)


def fit_trees(x, y, mi, rows, rounds: int = ROUNDS, share: float = SHARE, seed: int = 1):
    """LightGBM on a share of the snapshots `rows`, each market's together weighing the square root of their number."""
    import lightgbm as lgb
    weight = 1 / np.sqrt(np.bincount(mi))[mi]
    pick = rows[np.random.default_rng(seed).random(len(rows)) < share]
    return lgb.train({**TREES, "seed": seed}, lgb.Dataset(x[pick], y[pick], weight=weight[pick], feature_name=list(F.INPUTS)), rounds)


def flatten(booster) -> dict[str, np.ndarray]:
    """The booster's trees as plain arrays for forecast_inputs.predict."""
    out = {k: [] for k in ("feature", "threshold", "left", "right", "nan_left", "value")}
    roots = []

    def add(node) -> int:
        i = len(out["feature"])
        leaf = "leaf_value" in node
        for k, v in (("feature", -1 if leaf else node["split_feature"]), ("threshold", 0.0 if leaf else node["threshold"]),
                     ("left", 0), ("right", 0), ("nan_left", False), ("value", node["leaf_value"] if leaf else 0.0)):
            out[k].append(v)
        if not leaf:
            assert node["decision_type"] == "<="
            # Where the learner saw no gaps in an input, it reads a gap as zero.
            out["nan_left"][i] = node["default_left"] if node["missing_type"] == "NaN" else 0.0 <= node["threshold"]
            out["left"][i], out["right"][i] = add(node["left_child"]), add(node["right_child"])
        return i
    for tree in booster.dump_model()["tree_info"]:
        roots.append(add(tree["tree_structure"]))
    kinds = {"feature": np.int16, "threshold": np.float64, "left": np.int32, "right": np.int32, "nan_left": bool, "value": np.float64}
    return {"root": np.array(roots, np.int32), **{k: np.array(v, kinds[k]) for k, v in out.items()}}


# ---- the whole refit -----------------------------------------------------------------------------------------------------------

def worth_of_trades(h: History, start: int, until: int) -> tuple:
    """(skill, usual bet, two joint weights) of every trade's bettor, as known when the trade was made, and the last tables."""
    n = len(h.r)
    skill, usual = np.zeros(n, np.float32), np.full(n, F.USUAL_BET, np.float32)
    sport = h.sport[h.r]
    weeks = np.arange(start, until, WEEK)
    for at in weeks:
        i = np.flatnonzero((h.ts >= at) & (h.ts < at + WEEK))
        if len(i):
            s = Skill(h, int(at))
            skill[i], usual[i] = s.of(h.w[i], sport[i]), s.usual[h.w[i]]
    log.info("skill tables: %d weeks", len(weeks))
    rows, A = joint_rows(h, usual)
    b1, b2 = np.zeros(n, np.float32), np.zeros(n, np.float32)
    for at in np.arange(start, until, JOINT_DAYS * DAY):
        i = np.flatnonzero((h.ts >= at) & (h.ts < at + JOINT_DAYS * DAY))
        if len(i) and at >= start + 2 * JOINT_DAYS * DAY:            # the first weeks have too little to fit
            b = joint_fit(rows, A, int(at))
            b1[i], b2[i] = b[h.w[i]], b[h.w[i] + h.n_wallets]
    log.info("joint weights: %d rows, %d numbers", A.shape[0], A.nnz)
    return (skill, usual, b1, b2), (rows, A)


def save(path: Path, h: History, skill: Skill, joint: np.ndarray, trees: dict, wallets: dict[int, str], meta: dict) -> dict:
    """model.npz: the wallets that say something (by the first 8 bytes of their address), the trees and `meta`. wallets: the
    address of each id."""
    b1, b2 = joint[:h.n_wallets], joint[h.n_wallets:]
    known = np.zeros(h.n_wallets, bool)
    known[skill.known] = True
    keep = np.flatnonzero(known | (np.abs(b1) > 1e-3) | (np.abs(b2) > 1e-3))
    key = np.array([F.wallet_key(wallets[i]) for i in keep], np.uint64)
    o = np.argsort(key)
    keep, key = keep[o], key[o]
    place = np.full(h.n_wallets, -1)
    place[keep] = np.arange(len(keep))
    sw, sc = skill.key // F.SPORTS_AT_MOST, skill.key % F.SPORTS_AT_MOST
    ok = place[sw] >= 0
    k = place[sw[ok]] * F.SPORTS_AT_MOST + sc[ok]
    q = np.argsort(k)
    meta = {**meta, "inputs": list(F.INPUTS), "sports": h.sports, "wallets": len(keep)}
    np.savez_compressed(path, meta=json.dumps(meta), wallet=key, usual=skill.usual[keep], skill=skill.all[keep], b1=b1[keep], b2=b2[keep],
                        sport_key=k[q], sport_skill=skill.sport[ok][q], **{"tree_" + a: v for a, v in trees.items()})
    return meta


def check(h: History, D: dict, y, ok, now: int) -> dict:
    """The trees learned without the last week's games and tried on them, each market counting once: of the markets with calls of
    a cent or more, how far the calls said the price would move and how far it did."""
    late = h.gs[D["mi"][ok]] >= now - WEEK
    old, new = ok[~late], ok[late]
    if not len(old) or not len(new):
        return {"markets": 0}
    p = fit_trees(D["x"], y, D["mi"], old).predict(D["x"][new])
    big = np.abs(p) >= 1
    m = np.unique(D["mi"][new][big], return_inverse=True)[1]
    if not len(m):
        return {"markets": 0}
    n = np.bincount(m)
    said, moved = np.bincount(m, np.abs(p[big])) / n, np.bincount(m, np.sign(p[big]) * y[new][big]) / n
    return {"markets": len(n), "said": round(float(said.mean()), 2), "moved": round(float(moved.mean()), 2),
            "corr": round(float(np.corrcoef(p, y[new])[0, 1]), 3)}


def came_out(c: dict) -> bool:
    """Whether last week's calls came out: the prices moved at least half as far as they said (in the study's 16 weeks, from
    0.7 to 1.1 times as far). Under CHECK_MARKETS markets there is too little to say."""
    return c["markets"] < CHECK_MARKETS or c["moved"] >= c["said"] / 2


def learn(store: Path, now: int | None = None) -> tuple[Path, dict]:
    """The model from everything in the store, written beside it as model-<made>.npz."""
    t0, now = time.time(), int(now or time.time())
    start = now // DAY * DAY - LEARN_DAYS * DAY
    h = History(store, since=start - SKILL_DAYS * DAY, until=now)
    log.info("trades: %d in %d markets, %d bettors (%.0f s)", len(h.r), h.n, h.n_wallets, time.time() - t0)
    positions(h)
    worth, (rows, A) = worth_of_trades(h, start, now)
    mi, t = snapshots(h, start + 2 * JOINT_DAYS * DAY)
    D = table(h, mi, t, worth)
    y = target(h, D)
    ok = np.flatnonzero(np.isfinite(y))
    log.info("snapshots: %d of %d with a forecast (%.0f s)", len(ok), len(mi), time.time() - t0)
    week = check(h, D, y, ok, now)
    log.info("last week's games, called without them: %s", week)
    trees = flatten(fit_trees(D["x"], y, D["mi"], ok))
    wallets = dict(h.con.execute(f"SELECT w, wallet FROM read_parquet('{store}/wallets-*.parquet')").fetchall())
    made = datetime.now(timezone.utc)
    path = store / f"model-{made:%Y%m%dT%H%M%SZ}.npz"
    meta = save(path, h, Skill(h, now), joint_fit(rows, A, now), trees, wallets, {
        "made": made.isoformat(timespec="seconds"), "trades_to": int(h.ts.max()), "snapshots": len(ok), "week": week,
        "seconds": round(time.time() - t0)})
    log.info("model: %s", {k: v for k, v in meta.items() if k not in ("inputs", "sports")})
    return path, meta


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", default="forecast-store")
    ap.add_argument("--local", action="store_true", help="use the store as it is, and publish nothing")
    ap.add_argument("--force", action="store_true", help="refit even if the model is less than 6 days old")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)            # it logs every request, thousands of them
    store = Path(a.store)
    if a.local:
        learn(store)
        return
    from .forecast_store import refresh
    release = refresh(store, force=a.force)
    if release is None:
        return
    path, meta = learn(store)
    if not came_out(meta["week"]):
        raise SystemExit(f"refit not published: last week's calls of a cent or more didn't come out ({meta['week']})")
    release.upload(path, replace=False)
    log.info("published %s", path.name)


if __name__ == "__main__":
    main()
