"""The inputs of our own price forecast (sbmodel/forecast.py), worked out in one place so that a live scan and the weekly
refit (sbmodel/forecast_learn.py) can't differ. Only numpy is needed.

The forecast says how many cents a market's first outcome will move from its midpoint now to its last midpoint before the
start. It reads a market's trades (every bettor's, from Polymarket's public feed), its game's other markets, and what is
known of each bettor (the wallet table the refit makes):

  market    the last bid and ask that traded and how old they are, the moves over the last 10 minutes to 24 hours, what was
            bet and at what average price, the hours to the start, the sport, the bet type and the line.
  flow      every bettor's position in units of their usual bet, times the closing-line value a copier of them would have
            got (shrunk, by sport): the good bettors' flow and the bad ones', over the last 10 minutes, hour, 6 hours and
            since the market opened, here and in the game's other markets.
  weights   the same positions times one weight a wallet, all fitted together, so a copycat doesn't share the credit of the
            bettor it copies.
  others    the price the game's other markets imply: one expected margin (or total) behind a game's moneyline, spreads and
            totals, one chance a map behind an esports series, and home, draw and away adding up to 1.

Prices are of outcome 0, 0 to 1. A trade's direction is +1 when it bets on outcome 0 (buying it, or selling outcome 1).
"""
from __future__ import annotations

from collections import defaultdict

import numpy as np

GROUPS = ("nba", "nfl", "mlb", "nhl", "wnba", "cfb", "cbb", "ufc", "cs2", "lol", "dota2", "val", "tennis", "soccer", "esports", "other")
TYPES = ("moneyline", "spreads", "totals", "map_handicap", "child_moneyline")
TENNIS = ("atp", "wta", "itf", "utr")
ESPORTS = ("cs2", "lol", "dota2", "val", "hok", "mlbb", "ow", "sc2")
# How far a game's margin and its total land from what the market expects (standard deviations), from the prices games of
# before Nov 2026 closed at. A moneyline sits a little off the spreads in baseball.
MARGIN_SD = {"nba": 13.5, "nfl": 11.3, "cfb": 13.9, "cbb": 11.0, "mlb": 3.9, "nhl": 2.75, "wnba": 11.0}
TOTAL_SD = {"nba": 18.0, "nfl": 13.4, "cfb": 14.8, "cbb": 17.0, "mlb": 4.12, "nhl": 2.58, "wnba": 15.6}
MONEYLINE_SHIFT = {"mlb": -0.076}
MIN_SIBLING_USD = 100     # what a market must have traded for its price to say something about the others
USUAL_BET = 50.0          # a bettor we know nothing about
SPORTS_AT_MOST = 1024     # a model numbers a bettor's record in a sport: the bettor's row x this + the sport's number

WINDOWS = {"10m": 600, "1h": 3600, "3h": 10800, "6h": 21600}
INPUTS = (
    "agb", "aga", "lastask", "mom_10m", "mom_1h", "mom_3h", "mom_8h", "mom_24h", "v_1h", "v_6h", "v_all", "vw_1h", "vw_6h", "vw_all",
    "mid", "spr", "h", "hod", "grp", "mt", "ln", "kind", "dirn", "leg",
    "pos_10m", "pos_1h", "pos_6h", "pos_all", "neg_10m", "neg_1h", "neg_6h", "neg_all", "skv_1h", "skv_6h", "skv_all",
    "xpos_10m", "xpos_1h", "xpos_6h", "xpos_all", "xneg_10m", "xneg_1h", "xneg_6h", "xneg_all",
    "isd", "osd", "nsib", "dimp_1h", "dimp_6h", "gap", "gap_s",
    "w_all", "w_sum", "w_10m", "w_1h", "w_3h", "w_6h", "wn_1h", "wn_3h", "xw_sum", "xw_1h")
_KEY = 2 ** 33            # a market's row and a time in one sortable number

# A series' markets as functions of the chance of winning one map (246 steps from .01 to .99): the exact formulas, bent to
# where the prices of before Nov 2026 closed.
_G = np.linspace(0.01, 0.99, 246)
_Q = 1 - _G
_CURVES = np.clip(np.array([
    _G * _G * (3 - 2 * _G),                       # 0 best of 3: series
    .045 + .98 * _G * _G,                         # 1             -1.5 maps
    .045 + .98 * _Q * _Q,                         # 2             -1.5 maps, the other team's
    -.018 + 2 * _G * _Q,                          # 3             over 2.5 maps
    _G,                                           # 4 one map
    _G ** 3 * (1 + 3 * _Q + 6 * _Q * _Q),         # 5 best of 5: series
    .02 + 1.03 * _G ** 3 * (1 + 3 * _Q),          # 6             -1.5 maps
    .02 + 1.03 * _Q ** 3 * (1 + 3 * _G),          # 7             -1.5 maps, the other team's
    -.01 + 1.22 * _G ** 3,                        # 8             -2.5 maps
    -.01 + 1.22 * _Q ** 3,                        # 9             -2.5 maps, the other team's
    -.035 + 1 - _G ** 3 - _Q ** 3,                # 10            over 3.5 maps
    -.017 + 6 * _G * _G * _Q * _Q]), .01, .99)    # 11            over 4.5 maps
_CURVE_VAR = {"moneyline": .005 ** 2, "map_handicap": .04 ** 2, "totals": .04 ** 2, "child_moneyline": .045 ** 2}


def wallet_key(address: str) -> int:
    """A wallet in a model: the first 8 bytes of its address."""
    return int(address[2:18], 16)


# ---- the normal distribution (numpy has none) --------------------------------------------------------------------------

def norm_cdf(x):
    """Abramowitz and Stegun 7.1.26, within 1.5e-7."""
    x = np.asarray(x, float)
    z = np.abs(x) / np.sqrt(2.0)
    t = 1 / (1 + 0.3275911 * z)
    e = 1 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * np.exp(-z * z)
    return np.where(x >= 0, 0.5 * (1 + e), 0.5 * (1 - e))


def norm_pdf(x):
    return np.exp(-0.5 * np.asarray(x, float) ** 2) / np.sqrt(2 * np.pi)


def norm_ppf(p):
    """Acklam's approximation, within 1.2e-9 relative."""
    a = (-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02, 1.383577518672690e+02, -3.066479806614716e+01,
         2.506628277459239e+00)
    b = (-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02, 6.680131188771972e+01, -1.328068155288572e+01)
    c = (-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00, -2.549732539343734e+00, 4.374664141464968e+00,
         2.938163982698783e+00)
    d = (7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00, 3.754408661907416e+00)
    p = np.clip(np.asarray(p, float), 1e-12, 1 - 1e-12)
    tail = np.minimum(p, 1 - p)
    q = np.sqrt(-2 * np.log(tail))
    far = (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    q = p - 0.5
    r = q * q
    near = ((((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q
            / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1))
    return np.where(tail < 0.02425, np.where(p < 0.5, far, -far), near)


# ---- the markets ---------------------------------------------------------------------------------------------------------

def group(sport: str, o0: str) -> int:
    if sport in GROUPS[:12]:
        return GROUPS.index(sport)
    if sport in TENNIS:
        return GROUPS.index("tennis")
    if o0 == "Yes":
        return GROUPS.index("soccer")
    return GROUPS.index("esports" if sport in ESPORTS else "other")


def describe(ms: list[dict]) -> dict[str, np.ndarray]:
    """What never changes about each market. ms: dicts with ev (the game), sport, mt, line, o0 and o1 (the outcomes' names),
    leg (0 home, 1 draw, 2 away for one of a game's three Yes/No prices, else None) and gs (the start)."""
    n = len(ms)
    out = {k: np.zeros(n) for k in ("line", "sd", "shift", "side", "ln", "curve_var")}
    kind, dirn, leg = np.zeros(n, int), np.zeros(n), np.full(n, -1)
    curve, flip = np.full(n, -1), np.zeros(n, bool)
    games = defaultdict(list)
    for i, m in enumerate(ms):
        games[m["ev"]].append(i)
    for ix in games.values():
        first = next((ms[i]["o0"] for i in ix if ms[i]["mt"] == "moneyline"), None)   # the team the game is priced from
        totals = [ms[i]["line"] for i in ix if ms[i]["mt"] == "totals" and ms[i]["line"] is not None]
        handicaps = [ms[i]["line"] for i in ix if ms[i]["mt"] == "map_handicap" and ms[i]["line"] is not None]
        best_of_5 = min(totals, default=2.5) >= 3 or min(handicaps, default=-1.5) <= -2.5
        for i in ix:
            m, sport, mt = ms[i], ms[i]["sport"], ms[i]["mt"]
            line = float(m["line"]) if m["line"] is not None else 0.0
            is_first, is_second = first is not None and m["o0"] == first, first is not None and m["o1"] == first
            if sport in MARGIN_SD and mt in ("moneyline", "spreads") and (is_first or is_second):
                kind[i], dirn[i] = 1, 1 if is_first else -1
                out["sd"][i], out["shift"][i] = MARGIN_SD[sport], MONEYLINE_SHIFT.get(sport, 0.0) if mt == "moneyline" else 0.0
                out["side"][i] = 0.0 if mt == "moneyline" else abs(line) if is_first else -abs(line)
            elif sport in MARGIN_SD and mt == "totals":
                kind[i], out["sd"][i], out["side"][i] = 2, TOTAL_SD[sport], line
            elif sport in ESPORTS and (is_first or is_second or mt == "totals"):
                kind[i] = 3
                dirn[i] = 0 if mt == "totals" else 1 if is_first else -1
                if mt == "moneyline":
                    curve[i], flip[i] = 5 if best_of_5 else 0, not is_first
                elif mt == "child_moneyline":
                    curve[i], flip[i] = 4, not is_first
                elif mt == "map_handicap" and (line == -1.5 or (best_of_5 and line == -2.5)):
                    curve[i] = (1 if not best_of_5 else 6 if line == -1.5 else 8) + (0 if is_first else 1)
                elif mt == "totals":
                    curve[i] = {False: {2.5: 3}, True: {3.5: 10, 4.5: 11}}[best_of_5].get(line, -1)
                out["curve_var"][i] = _CURVE_VAR.get(mt, 0.0)
            if m.get("leg") in (0, 1, 2) and mt == "moneyline":
                kind[i], leg[i], dirn[i] = 4, m["leg"], (1, 0, -1)[m["leg"]]
            out["line"][i], out["ln"][i] = line, abs(line)
    names = {ev: k for k, ev in enumerate(games)}
    return {**out, "ev": np.array([names[m["ev"]] for m in ms], np.int64), "gs": np.array([m["gs"] for m in ms], np.int64),
            "kind": kind, "dirn": dirn, "leg": leg, "curve": curve, "flip": flip,
            "grp": np.array([group(m["sport"], m["o0"]) for m in ms]), "mt": np.array([TYPES.index(m["mt"]) for m in ms])}


# ---- the trades ----------------------------------------------------------------------------------------------------------

def by_bettor(mk, w):
    """The order that puts each bettor's trades in each market together, in the order they happened. w: whole numbers from 0."""
    return np.argsort(mk * (int(w.max()) + 1 if len(w) else 1) + w, kind="stable")


def running_net(mk, w, signed, o=None):
    """Each trade's bettor's net bet on outcome 0 in that market, in dollars, before and after the trade. o: by_bettor's order,
    if it is there already."""
    o = by_bettor(mk, w) if o is None else o
    total = np.cumsum(signed[o])
    new = np.r_[True, (np.diff(mk[o]) != 0) | (np.diff(w[o]) != 0)] if len(o) else np.zeros(0, bool)
    before_group = np.where(new, total - signed[o], 0.0)
    start = np.maximum.accumulate(np.where(new, np.arange(len(o)), 0))
    after = np.empty(len(mk))
    after[o] = total - before_group[start]
    return after - signed, after


class Trades:
    """Every trade of some markets before their start, sorted by market (its row in describe's arrays) and then in the order
    they happened, with each one's part in the flows added up from the market's first trade on.

    taker: the row of the order that took a price (its maker's row is in too); d: +1 or -1; usd; p0: the price of outcome 0;
    w: a bettor's number, from 0. skill, usual, b1, b2: that bettor's row of the wallet table, for every trade. Without them
    only the quotes and the dollars bet are worked out."""

    def __init__(self, n_markets, mk, ts, taker, d, usd, p0, w=None, skill=None, usual=None, b1=None, b2=None):
        self.mk, self.ts, self.p0 = np.asarray(mk, np.int64), np.asarray(ts, np.int64), np.asarray(p0, float)
        self.key = self.mk * _KEY + self.ts
        self.lo = np.searchsorted(self.mk, np.arange(n_markets))
        taker, d, took = np.asarray(taker, bool), np.asarray(d), np.asarray(usd, float) * np.asarray(taker, bool)
        self.sums = {}
        self._add(v=took)
        if w is not None:
            before, after = running_net(self.mk, np.asarray(w, np.int64), d * np.asarray(usd, float))
            size = np.maximum(usual, 5.0)
            du = np.clip(after / size, -2, 2) - np.clip(before / size, -2, 2)
            size = np.maximum(usual, 10.0)
            dx = after / (np.abs(after) + size) - before / (np.abs(before) + size)
            good = np.abs(du) * np.maximum(skill, 0.0)
            self._add(pos=du * np.maximum(skill, 0.0), neg=du * np.minimum(skill, 0.0), w=np.nan_to_num(b1) * dx,
                      wn=np.nan_to_num(b2) * dx, good=good, good_p=good * self.p0, vp=took * self.p0)
        # A resting order that traded shows the bid (it was buying outcome 0) or the ask at that moment.
        ix = np.arange(len(self.mk))
        self.last_bid = np.maximum.accumulate(np.where(~taker & (d > 0), ix, -1)) if len(ix) else ix
        self.last_ask = np.maximum.accumulate(np.where(~taker & (d < 0), ix, -1)) if len(ix) else ix

    def _add(self, **columns):
        self.sums.update({k: np.concatenate([[0.0], np.cumsum(v)]) for k, v in columns.items()})

    def upto(self, mi, t):
        """How many rows come up to time t in market mi (an index into the running sums)."""
        return np.searchsorted(self.key, mi * _KEY + t, side="right")

    def since(self, k, mi, end, start):
        return self.sums[k][end] - self.sums[k][start]

    def quotes(self, mi, t, end=None):
        """The best bid and ask as the last trades show them, the seconds since each traded, and whether the last trade was at
        the ask. A side that hasn't traded in 10 minutes is put 1 to 2 cents from the one that has. No trade yet: NaN."""
        end = self.upto(mi, t) if end is None else end
        lo, n = self.lo[mi], len(self.ts)
        if not n:
            none = np.full(len(mi), np.nan)
            return none, none, none, none, none
        j = np.maximum(end - 1, 0)
        jb, ja = np.where(end > lo, self.last_bid[j], -1), np.where(end > lo, self.last_ask[j], -1)
        has_b, has_a = jb >= lo, ja >= lo
        pb, pa = np.where(has_b, self.p0[jb], np.nan), np.where(has_a, self.p0[ja], np.nan)
        tb, ta = np.where(has_b, t - self.ts[jb], 1e6), np.where(has_a, t - self.ts[ja], 1e6)
        at_ask = np.where(has_a & has_b, ja > jb, has_a)
        with np.errstate(invalid="ignore"):
            step = np.where(has_a & has_b, np.clip(pa - pb, .01, .02), .02)
            bid = np.where(at_ask, np.where(has_b & (tb < 600) & (pb < pa), pb, pa - step), pb)
            ask = np.where(at_ask, pa, np.where(has_a & (ta < 600) & (pa > pb), pa, pb + step))
        return bid, ask, tb, ta, np.where(has_a | has_b, at_ask, np.nan).astype(float)


# ---- the price the game's other markets imply -------------------------------------------------------------------------------

def implied(M, mi, at, bid, ask, tb, ta, volume):
    """(price implied by the other markets of the game, its standard deviation, how many of them, this market's own standard
    deviation). at: one number for each game and moment, so that only prices of the same moment meet."""
    n, mid = len(mi), (bid + ask) / 2
    price, sd, others = np.full(n, np.nan), np.full(n, np.nan), np.zeros(n)
    hours = np.minimum(np.maximum(tb, ta), 172800) / 3600
    with np.errstate(invalid="ignore"):
        gap = ask - bid
        var = (gap / 2) ** 2 * .5 + .004 ** 2 + .006 ** 2 * np.minimum(hours, 24)
        ok = (mid > .03) & (mid < .97) & (gap < .15) & (gap > 0) & (volume >= MIN_SIBLING_USD)
    kind = M["kind"][mi]
    for k in (1, 2):                      # one expected margin, or one expected total, behind the game's prices
        j = np.flatnonzero(ok & (kind == k))
        if not len(j):
            continue
        i = mi[j]
        s, d, side, shift = M["sd"][i], (M["dirn"][i] if k == 1 else np.ones(len(i))), M["side"][i], M["shift"][i]
        z = norm_ppf(mid[j]) * d - shift
        w = norm_pdf(z) ** 2 / (s ** 2 * (var[j] + .007 ** 2))
        g = np.unique(at[j], return_inverse=True)[1]
        W, X, c = np.bincount(g, w), np.bincount(g, w * (side + s * z)), np.bincount(g)
        more = c[g] >= 2
        with np.errstate(all="ignore"):
            rest = W[g] - w
            expected = (X[g] - w * (side + s * z)) / rest
            p, e = norm_cdf(((expected - side) / s + shift) * d), norm_pdf(z) / (s * np.sqrt(rest))
        price[j[more]], sd[j[more]], others[j[more]] = p[more], e[more], c[g][more] - 1
    j = np.flatnonzero(ok & (kind == 4))  # home, draw and away add up to 1
    if len(j):
        g = np.unique(at[j], return_inverse=True)[1]
        c, S, V = np.bincount(g), np.bincount(g, mid[j]), np.bincount(g, var[j])
        all3 = (c[g] == 3) & (np.abs(S[g] - 1) < .12)
        price[j[all3]], sd[j[all3]] = 1 - (S[g] - mid[j])[all3], np.sqrt(V[g] - var[j])[all3]
        others[j[all3]] = 2
    j = np.flatnonzero(ok & (kind == 3) & (M["curve"][mi] >= 0))   # one chance a map behind an esports series
    if len(j):
        j = j[np.argsort(at[j], kind="stable")]
        start = np.r_[0, np.flatnonzero(np.diff(at[j])) + 1]
        size = np.diff(np.r_[start, len(j)])
        many = np.repeat(size >= 2, size)
        j = j[many]
        size = size[size >= 2]
        for a, b in _chunks(size, 60_000):
            jj, sz = j[a[0]:a[1]], size[b[0]:b[1]]
            i, first = mi[jj], np.r_[0, np.cumsum(sz)[:-1]]
            p = np.where(M["flip"][i], 1 - mid[jj], mid[jj])
            cost = (_CURVES[M["curve"][i]] - p[:, None]) ** 2 / (var[jj] + M["curve_var"][i])[:, None]
            rest = np.repeat(np.add.reduceat(cost, first, axis=0), sz, axis=0) - cost
            w = np.exp(-.5 * (rest - rest.min(1, keepdims=True)))
            w /= w.sum(1, keepdims=True)
            f = _CURVES[M["curve"][i]]
            m = (w * f).sum(1)
            sd[jj] = np.sqrt((w * (f - m[:, None]) ** 2).sum(1))
            price[jj], others[jj] = np.where(M["flip"][i], 1 - m, m), np.repeat(sz, sz) - 1
    return price, sd, others, np.sqrt(var)


def _chunks(size, rows):
    """Whole groups at a time, about `rows` rows each: ((first row, end row), (first group, end group))."""
    end = np.cumsum(size)
    a = g = 0
    while g < len(size):
        h = max(g + 1, int(np.searchsorted(end, a + rows, side="right")))
        yield (a, int(end[h - 1])), (g, h)
        a, g = int(end[h - 1]), h


# ---- the inputs ----------------------------------------------------------------------------------------------------------

def _log(a):
    return np.sign(a) * np.log1p(np.abs(a))


def inputs(M: dict, T: Trades, mi, t) -> dict[str, np.ndarray]:
    """INPUTS for market mi[k] at time t[k], and `bid`, `ask`, `implied` and `volume` (dollars bet so far). Every market of a
    game that has traded should be in at the same t: they feed each other."""
    mi, t = np.asarray(mi, np.int64), np.asarray(t, np.int64)
    X = {}
    end, lo = T.upto(mi, t), T.lo[mi]
    begin = {"all": lo, **{k: T.upto(mi, t - s) for k, s in WINDOWS.items()}}
    bid, ask, tb, ta, X["lastask"] = T.quotes(mi, t, end)
    mid = (bid + ask) / 2
    X["agb"], X["aga"], X["mid"], X["spr"] = tb, ta, mid, 100 * (ask - bid)
    for name, s in (("10m", 600), ("1h", 3600), ("3h", 10800), ("8h", 28800), ("24h", 86400)):
        b, a, *_ = T.quotes(mi, t - s)
        X["mom_" + name] = np.nan_to_num(100 * (mid - (a + b) / 2))
    X["h"], X["hod"] = np.log(np.maximum(M["gs"][mi] - t, 0) / 3600 + .1), (t // 3600) % 24
    for k in ("grp", "mt", "ln", "kind", "dirn", "leg"):
        X[k] = M[k][mi]

    part = {(k, w): T.since(k, mi, end, b) for k in ("pos", "neg", "w", "wn", "good", "good_p", "v", "vp") for w, b in begin.items()}
    volume = part["v", "all"]
    with np.errstate(invalid="ignore", divide="ignore"):
        for w in ("1h", "6h", "all"):
            X["v_" + w] = np.log1p(part["v", w])
            X["vw_" + w] = np.where(part["v", w] > 20, np.clip(100 * (part["vp", w] / part["v", w] - mid), -15, 15), 0)
            X["skv_" + w] = np.where(part["good", w] > .05, np.clip(100 * (part["good_p", w] / part["good", w] - mid), -15, 15), 0)

    at = np.unique(M["ev"][mi] * _KEY + t, return_inverse=True)[1]
    d, total = M["dirn"][mi], M["kind"][mi] == 2

    def elsewhere(x):
        """The same flow in the game's other markets, turned this market's way: sides with sides, totals with totals."""
        sides, totals = np.bincount(at, d * x), np.bincount(at, np.where(total, x, 0))
        return np.where(total, totals[at] - x, np.where(d != 0, d * (sides[at] - d * x), 0))

    for k in ("pos", "neg"):
        for w in ("10m", "1h", "6h", "all"):
            X[f"{k}_{w}"], X[f"x{k}_{w}"] = _log(part[k, w]), _log(elsewhere(part[k, w]))
    X["w_all"], X["w_sum"] = part["w", "all"], part["w", "all"] + part["wn", "3h"]
    for w in ("10m", "1h", "3h", "6h"):
        X["w_" + w] = part["w", w]
    X["wn_1h"], X["wn_3h"] = part["wn", "1h"], part["wn", "3h"]
    X["xw_sum"], X["xw_1h"] = elsewhere(X["w_sum"]), elsewhere(X["w_1h"])

    price, X["isd"], X["nsib"], X["osd"] = implied(M, mi, at, bid, ask, tb, ta, volume)
    for name, s in (("1h", 3600), ("6h", 21600)):
        e = T.upto(mi, t - s)
        b, a, bb, aa, _ = T.quotes(mi, t - s, e)
        X["dimp_" + name] = np.nan_to_num(100 * (price - implied(M, mi, at, b, a, bb, aa, T.since("v", mi, e, lo))[0]))
    X["gap"] = np.clip(100 * (price - mid), -20, 20)
    X["gap_s"] = X["gap"] * X["osd"] ** 2 / (X["osd"] ** 2 + X["isd"] ** 2 + 1e-4)
    return {**{k: np.asarray(X[k], np.float32) for k in INPUTS}, "bid": bid, "ask": ask, "implied": price, "volume": volume}


def usable(X: dict) -> np.ndarray:
    """Where a forecast means something: a price with two sides at most 10 cents apart, not near 0 or 1."""
    with np.errstate(invalid="ignore"):
        gap = X["ask"] - X["bid"]
        return (gap > 0) & (gap <= .1 + 1e-9) & (X["mid"] > .03) & (X["mid"] < .97)


# ---- the trees -------------------------------------------------------------------------------------------------------------

def predict(trees: dict, X: np.ndarray) -> np.ndarray:
    """The forecast in cents from the refit's trees (forecast_learn.flatten): each row walks each tree from its root. trees:
    root (a node a tree), feature, threshold, left, right, nan_left, and value (used where feature is -1, a leaf)."""
    X = np.asarray(X, np.float32).astype(np.float64)
    out, rows = np.zeros(len(X)), np.arange(len(X))
    for root in trees["root"]:
        node = np.full(len(X), root)
        while True:
            f = trees["feature"][node]
            go = f >= 0
            if not go.any():
                break
            x = X[rows, np.maximum(f, 0)]
            left = np.where(np.isnan(x), trees["nan_left"][node], x <= trees["threshold"][node])
            node = np.where(go, np.where(left, trees["left"][node], trees["right"][node]), node)
        out += trees["value"][node]
    return out
