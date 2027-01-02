"""Our own price forecast at every bet scan, and the paper bets it makes (the study is in research/calls/RESULTS.md).

For every sides, totals and esports-map market of a game that starts in the next 48 hours, the forecast ("the call") says how
many cents the price will move by the start. It reads what every bettor on Polymarket did there, not only the tails, from the
public feeds (forecast_feed.py), in about 10 seconds. The inputs are in forecast_inputs.py; what each bettor is worth and the
trees come from the weekly refit (forecast_learn.py), as the newest model on the repository's `forecast` release.

A scan works it out in a thread of its own once the tails' new bets are in (Scan), while the positions are put together, so it
costs the scan next to nothing, and an error in it never stops the scan. It is used twice:

1. The rules' bets. Every side Hasan's rules decide keeps the call on it (rule_extras.call_cents). With the setting
   `rule_forecast` at 1, a side that passes every other check is a BET only if there is a call and it is `rule_forecast_min`
   cents or more (0: not against the bet). There is no call where the game hasn't traded in the last `rule_forecast_quiet`
   minutes, or where the market has had under $300 bet on it; in the study those bets did no better than the ones the call was
   against. Nor is there one for a game that has begun, whatever start we have for it. Markets of a kind the forecast doesn't
   read (forecast_feed.reads: soccer's totals and spreads, mostly) are decided without it, and so is everything if the whole
   forecast fails; the bet then says so.
2. Its own paper bets (forecast_bets). A side with a call of `forecast_min_cents` (1) or more gets a paper buy resting at the
   best bid, `forecast_min_hours` (3) or more before the start, in every sport but tennis: the study's calls lost there, and
   close to the start. The buy stands until the next scan, which leaves it, moves it to the best bid then, or takes it off. The
   stake is a quarter Kelly on the call, $50 at least, $500 a game with all its forecast bets. These bets are on paper, apart
   from the rules' bets, and no alert is sent for them.

Whether a resting buy fills depends on its place in line, so each bet is followed three ways: `touch`, someone sold at our
price (first in line); `queue`, as many shares were sold at our price as were resting there when the buy went in, and ours too;
`below`, the price traded below ours (last in line). A real buy lands between the first and the last, near the middle one.
Each keeps the time, price and stake of its fill. grade adds the last midpoint before the start and the result.
"""
from __future__ import annotations

import json
import logging
import math
import os
import tempfile
import threading
import time
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path

import numpy as np

from . import catalogue, forecast_feed
from . import forecast_inputs as F
from .client import PolymarketClient
from .grading import began_early
from .release import Release

log = logging.getLogger(__name__)

AHEAD_HOURS = 48
MIN_VOLUME = 300              # dollars bet on a market before its call means anything
QUIET_MIN = 10                # a paper bet needs a trade in the game this recently, as in the study
MAX_GAP = 0.10                # and an order book at most this wide
WAIT_S = 90                   # how long the rules wait for the call once they are ready to decide
STALE_DAYS = 30               # a model this old is not used
UNIT = 50.0                   # the smallest stake, in dollars
# model_params rows of the same name override these.
DEFAULTS = {"forecast_bets": 1, "forecast_min_cents": 1.0, "forecast_min_hours": 3.0, "bankroll": 10_000.0,
            "forecast_kelly_fraction": 0.25, "forecast_max_game": 500.0}


# ---- the model ------------------------------------------------------------------------------------------------------------

def fetch_model(folder: Path) -> Path:
    """The newest model on the repository's release."""
    from .forecast_store import TAG, newest_model
    release = Release(TAG)
    assets = release.assets()
    name = newest_model(assets)
    if name is None:
        raise RuntimeError(f"forecast: the {TAG} release has no model")
    return release.download(assets[name], folder / name)


class Model:
    """A refit's model: what each bettor is worth, and the trees."""

    def __init__(self, path: Path):
        with np.load(path) as z:
            self.meta = json.loads(str(z["meta"]))
            self.wallet, self.usual, self.skill = z["wallet"], z["usual"], z["skill"]
            self.b1, self.b2 = z["b1"], z["b2"]
            self.sport_key, self.sport_skill = z["sport_key"], z["sport_skill"]
            self.trees = {k[5:]: z[k] for k in z.files if k.startswith("tree_")}
        if tuple(self.meta["inputs"]) != F.INPUTS:
            raise RuntimeError("forecast: the model was made from other inputs than this code's; refit it")
        self.sports = {s: i for i, s in enumerate(self.meta["sports"])}

    def age_days(self) -> float:
        return (time.time() - self.meta["trades_to"]) / 86400

    def worth(self, addresses: list[str], sports: list[str]) -> tuple[np.ndarray, ...]:
        """(skill in the sport, usual bet, two joint weights) for each address; a bettor the model doesn't know has no skill and
        no weight."""
        key = np.array([_wallet_key(a) for a in addresses], np.uint64)
        j = np.minimum(np.searchsorted(self.wallet, key), len(self.wallet) - 1)
        known = self.wallet[j] == key
        k = j.astype(np.int64) * F.SPORTS_AT_MOST + np.array([self.sports.get(s, F.SPORTS_AT_MOST - 1) for s in sports], np.int64)
        i = np.minimum(np.searchsorted(self.sport_key, k), len(self.sport_key) - 1)
        skill = np.where(self.sport_key[i] == k, self.sport_skill[i], self.skill[j])
        return (np.where(known, skill, 0.0), np.where(known, self.usual[j], F.USUAL_BET), np.where(known, self.b1[j], 0.0),
                np.where(known, self.b2[j], 0.0))


def _wallet_key(address: str) -> int:
    try:
        return F.wallet_key(address)
    except ValueError:
        return 0


# ---- the trades --------------------------------------------------------------------------------------------------------------

class Tape:
    """The trades of some markets as arrays, from forecast_feed.trades' rows."""

    def __init__(self, markets: list[dict], rows: list[tuple], model: Model | None = None):
        self.markets = markets
        self.place = {t: (i, k) for i, m in enumerate(markets) for k, t in enumerate(m["tokens"])}
        i, ts, taker, buy, oi, price, size, wallet = zip(*rows) if rows else [()] * 8
        self.mk, self.ts, self.taker = np.array(i, np.int64), np.array(ts, np.int64), np.array(taker, bool)
        oi, price, self.size = np.array(oi, np.int64), np.array(price, float), np.array(size, float)
        self.d, self.p0 = np.where(np.array(buy, bool) == (oi == 0), 1, -1), np.where(oi == 0, price, 1 - price)
        worth = ()
        if model is not None:
            numbers: dict[str, int] = {}
            worth = (np.array([numbers.setdefault(w, len(numbers)) for w in wallet], np.int64),
                     *model.worth(wallet, [markets[k]["sport"] for k in i]))
        self.trades = F.Trades(len(markets), self.mk, self.ts, self.taker, self.d, price * self.size, self.p0, *worth)

    def against(self, i: int, side: int, since: int, until: int) -> tuple:
        """What a resting buy of market i's side could have filled from after `since`, up to `until`: (time, that side's price,
        shares sold there into the bids) of every trade."""
        a, b = np.searchsorted(self.mk, [i, i + 1])
        k = np.arange(a, b)
        k = k[(self.ts[k] > since) & (self.ts[k] <= until) & ~self.taker[k]]      # each resting order that traded
        return self.ts[k], self.p0[k] if side == 0 else 1 - self.p0[k], np.where(self.d[k] == (1 if side == 0 else -1), self.size[k], 0.0)

    def mid(self, i: int, side: int, at: int, oldest: float = math.inf) -> float | None:
        """The midpoint at a moment. oldest: None as well if the market last traded more seconds before it than this."""
        bid, ask, since_bid, since_ask, _ = self.trades.quotes(np.array([i]), np.array([at]))
        mid = float(bid[0] + ask[0]) / 2
        return None if math.isnan(mid) or min(since_bid[0], since_ask[0]) > oldest else mid if side == 0 else 1 - mid

    def close(self, i: int, side: int, oldest: float = math.inf) -> float | None:
        """The last midpoint before the start."""
        return self.mid(i, side, self.markets[i]["gs"] - 1, oldest)


def fills(ts, price, shares, ours: float, ahead: float, stake: float) -> dict[str, int | None]:
    """When a resting buy at `ours` filled, three ways (see the module doc). ahead: the shares resting there before it."""
    eps = 1e-4
    lower = np.flatnonzero(price < ours - eps)
    here = np.where(price <= ours + eps, shares, 0.0)
    first = np.flatnonzero((here > 0) | (price < ours - eps))
    through = np.flatnonzero((np.cumsum(here) >= ahead + stake / ours) | (price < ours - eps))
    return {w: int(ts[ix[0]]) if len(ix) else None for w, ix in (("touch", first), ("queue", through), ("below", lower))}


# ---- one scan ------------------------------------------------------------------------------------------------------------------

class Calls:
    """One moment's forecasts. cents[i]: how far outcome 0 of markets[i] should move by the start (NaN: no call)."""

    def __init__(self, tape: Tape, at: int, model: Model):
        self.tape, self.markets, self.at, self.made = tape, tape.markets, at, model.meta["made"]
        n = len(self.markets)
        self.cents, self.mid = np.full(n, np.nan), np.full(n, np.nan)
        self.volume, self.quiet = np.zeros(n), np.full(n, np.inf)        # dollars bet; minutes since the game last traded
        if not len(tape.mk):
            return
        M = F.describe(self.markets)
        traded, first = np.unique(tape.mk, return_index=True)
        X = F.inputs(M, tape.trades, traded, np.full(len(traded), at))
        good = F.usable(X) & (X["volume"] >= MIN_VOLUME)
        self.cents[traded[good]] = F.predict(model.trees, np.column_stack([X[k][good] for k in F.INPUTS]))
        self.mid[traded], self.volume[traded] = X["mid"], X["volume"]
        latest = np.full(int(M["ev"].max()) + 1, -np.inf)
        np.maximum.at(latest, M["ev"][traded], np.maximum.reduceat(tape.ts, first))
        self.quiet = (at - latest[M["ev"]]) / 60

    def side(self, token: str) -> dict | None:
        """The call on one side: cents (None without a call), its midpoint, the dollars bet on its market and the minutes since
        its game last traded. None for a market the forecast doesn't cover."""
        if token not in self.tape.place:
            return None
        i, k = self.tape.place[token]
        cents, mid = float(self.cents[i]), float(self.mid[i])
        return {"cents": None if math.isnan(cents) else cents if k == 0 else -cents, "volume": float(self.volume[i]),
                "mid": None if math.isnan(mid) else mid if k == 0 else 1 - mid, "quiet": float(self.quiet[i])}


def work_out(client: PolymarketClient, model: Model) -> Calls:
    at = int(time.time())
    markets = forecast_feed.markets(client, at, at + AHEAD_HOURS * 3600)
    t1 = time.time()
    calls = Calls(Tape(markets, forecast_feed.trades(client, markets, until=at), model), at, model)
    log.info("forecast: %d markets, %d trades, %d calls, %d of a cent or more; markets read in %.0f s, trades in %.0f s; model of %s",
             len(markets), len(calls.tape.mk), int(np.isfinite(calls.cents).sum()), int((np.abs(np.nan_to_num(calls.cents)) >= 1).sum()),
             t1 - at, time.time() - t1, calls.made)
    return calls


class Scan:
    """The forecast worked out in a thread of its own beside the scan. get() waits for it, and gives None if it failed.
    FORECAST_MODEL names a model file to use instead of the release's newest."""

    def __init__(self, client: PolymarketClient):
        self.calls, self.client = None, client
        self.thread = threading.Thread(target=self._run, name="forecast", daemon=True)
        self.thread.start()

    def _run(self):
        try:
            with tempfile.TemporaryDirectory() as folder:
                path = os.environ.get("FORECAST_MODEL")
                model = Model(Path(path) if path else fetch_model(Path(folder)))
            if model.age_days() > STALE_DAYS:
                raise RuntimeError(f"forecast: the model's last trades are {model.age_days():.0f} days old, over {STALE_DAYS}; refit it")
            self.calls = work_out(self.client, model)
        except Exception:
            log.exception("forecast not worked out this scan")

    def get(self, wait: float = WAIT_S) -> Calls | None:
        self.thread.join(wait)
        if self.thread.is_alive():
            log.warning("forecast still running after %.0f s more: going on without it", wait)
            return None
        return self.calls


# ---- the rules' bets --------------------------------------------------------------------------------------------------------------

def check(call: dict | None, prm: dict) -> tuple[str | None, str | None]:
    """What the call says of a side the rules would bet: (check, why) if it stops the bet, else (None, None)."""
    if call is None:
        return "no_call", f"no forecast: under ${forecast_feed.MIN_VOLUME} bet on this market so far, or its game has begun"
    if call["cents"] is None:
        if call["volume"] < MIN_VOLUME:
            return "no_call", f"no forecast: ${call['volume']:,.0f} bet on this market so far, needs ${MIN_VOLUME}"
        return "no_call", "no forecast: the market has no clear price"
    if call["quiet"] > prm["rule_forecast_quiet"]:
        return "no_call", f"no forecast: the game last traded {call['quiet']:.0f} minutes ago"
    if call["cents"] < prm["rule_forecast_min"]:
        return "call", f"our forecast has the price at {call['cents']:+.1f}c by the start, needs {prm['rule_forecast_min']:g} or more"
    return None, None


def unread(conn, conds: list[str]) -> set[str]:
    """Those of these markets that are of a kind the forecast doesn't read, so its silence says nothing about them."""
    rows = conn.execute("SELECT condition_id, sport, market_type, event_slug FROM markets WHERE condition_id = ANY(%s)", (conds,)).fetchall()
    conn.commit()
    return {r["condition_id"] for r in rows if not forecast_feed.reads(r["sport"], r["market_type"], r["event_slug"])}


LOG_SQL = """UPDATE rule_extras SET call_at = to_timestamp(%s), call_cents = %s, call_mid = %s, call_volume = %s, call_quiet = %s
             WHERE token_id = %s"""


def log_calls(conn, calls: Calls | None, tokens: set[str]) -> int:
    """Keep the call on the sides just written to rule_picks, whether it decides or not. An error here is logged and the scan
    goes on; the bets are already saved."""
    if calls is None or not tokens:
        return 0
    rows = []
    for t in sorted(tokens):
        c = calls.side(t) or {"cents": None, "mid": None, "volume": None, "quiet": None}
        quiet = c["quiet"] if c["quiet"] is not None and math.isfinite(c["quiet"]) else None
        rows.append((calls.at, c["cents"], c["mid"], c["volume"], quiet, t))
    try:
        with conn.cursor() as cur:
            cur.executemany(LOG_SQL, rows)
        conn.commit()
        return len(rows)
    except Exception:
        conn.rollback()
        log.exception("calls not logged this scan")
        return 0


# ---- its own paper bets --------------------------------------------------------------------------------------------------------------

WAYS = ("touch", "queue", "below")
STANDING_SQL = "SELECT * FROM forecast_bets WHERE order_at IS NOT NULL AND game_start > now()"
FILL_SQL = """UPDATE forecast_bets SET {w}_at = to_timestamp(%s), {w}_price = order_price, {w}_stake = order_stake, updated_at = now()
              WHERE token_id = %s"""
ORDER_SQL = """
INSERT INTO forecast_bets (token_id, condition_id, event_slug, event_title, question, sport, market_type, line, outcome, game_start,
                           order_at, order_price, order_ask, order_ahead, order_stake, call_cents, call_mid, model)
VALUES (%(token_id)s, %(condition_id)s, %(event_slug)s, %(event_title)s, %(question)s, %(sport)s, %(market_type)s, %(line)s, %(outcome)s,
        to_timestamp(%(gs)s), to_timestamp(%(at)s), %(bid)s, %(ask)s, %(ahead)s, %(stake)s, %(cents)s, %(mid)s, %(model)s)
ON CONFLICT (token_id) DO UPDATE SET
    order_at = EXCLUDED.order_at, order_price = EXCLUDED.order_price, order_ask = EXCLUDED.order_ask, order_ahead = EXCLUDED.order_ahead,
    order_stake = EXCLUDED.order_stake, call_cents = EXCLUDED.call_cents, call_mid = EXCLUDED.call_mid, model = EXCLUDED.model,
    game_start = EXCLUDED.game_start, scans = forecast_bets.scans + 1, updated_at = now()
"""
KEEP_SQL = """UPDATE forecast_bets SET call_cents = %(cents)s, call_mid = %(mid)s, scans = scans + 1, game_start = to_timestamp(%(gs)s),
              updated_at = now() WHERE token_id = %(token_id)s"""
# A game that began before the start we had: nothing that filled in play counts, and the close is read again.
EARLY_SQL = f"""UPDATE forecast_bets SET game_start = %(start)s, close_price = NULL, updated_at = now(),
              {", ".join(f"{w}_{c} = CASE WHEN {w}_at < %(start)s THEN {w}_{c} END" for w in WAYS for c in ("at", "price", "stake"))}
              WHERE token_id = %(token)s RETURNING *"""


def settings(conn) -> dict:
    prm = dict(DEFAULTS)
    for r in conn.execute("SELECT key, value FROM model_params WHERE key = ANY(%s)", (list(DEFAULTS),)):
        prm[r["key"]] = float(r["value"])
    conn.commit()
    return prm


def wanted(calls: Calls, prm: dict) -> list[dict]:
    """The sides the forecast would buy, the strongest call first."""
    out = []
    for i, m in enumerate(calls.markets):
        c = float(calls.cents[i])
        if (math.isnan(c) or abs(c) < prm["forecast_min_cents"] or calls.quiet[i] > QUIET_MIN or m["sport"] in F.TENNIS
                or m["gs"] - calls.at < prm["forecast_min_hours"] * 3600):
            continue
        k = 0 if c > 0 else 1
        mid = float(calls.mid[i]) if k == 0 else 1 - float(calls.mid[i])
        out.append({"token_id": m["tokens"][k], "condition_id": m["cond"], "event_slug": m["ev"], "event_title": m["title"],
                    "question": m["question"], "sport": m["sport"], "market_type": m["mt"], "line": m["line"],
                    "outcome": m["o0"] if k == 0 else m["o1"], "gs": m["gs"], "cents": abs(c), "mid": mid, "model": calls.made})
    return sorted(out, key=lambda x: -x["cents"])


def best(book: dict) -> tuple[float | None, float | None, float]:
    """(best bid, best ask, shares resting at that bid) of an order book."""
    bids, asks = ([(float(x["price"]), float(x["size"])) for x in book.get(k) or [] if float(x["size"]) > 0] for k in ("bids", "asks"))
    bid = max((p for p, _ in bids), default=None)
    return bid, min((p for p, _ in asks), default=None), sum(s for p, s in bids if p == bid)


def orders(want: list[dict], books: dict[str, dict], standing: dict[str, dict], filled: dict[str, float], prm: dict,
           at: int) -> tuple[list[dict], list[dict]]:
    """(buys to put in or move, buys to leave where they are). A wanted side gets a buy at the best bid, a quarter Kelly on the
    call, inside its game's cap with what has filled there (filled: dollars by game) and the game's other buys. One already
    resting at that price keeps its place in line and its stake. A side is left out if the bid leaves nothing of the call, its
    stake is under $50, or its book is wide open."""
    put, keep, taken = [], [], defaultdict(float, filled)
    for w in want:
        bid, ask, ahead = best(books.get(w["token_id"]) or {})
        if bid is None or ask is None or not 0 < bid < ask < 1 or ask - bid > MAX_GAP + 1e-9:
            continue
        fair = w["mid"] + w["cents"] / 100
        room = prm["forecast_max_game"] - taken[w["event_slug"]]
        stake = math.floor(min(prm["bankroll"] * prm["forecast_kelly_fraction"] * (fair - bid) / (1 - bid), room) + 1e-9)
        if stake < UNIT:
            continue
        old = standing.get(w["token_id"])
        if old and abs(old["order_price"] - bid) < 1e-6 and old["order_stake"] <= room:
            keep.append(w)
            taken[w["event_slug"]] += old["order_stake"]
        else:
            put.append({**w, "bid": bid, "ask": ask, "ahead": ahead, "stake": stake, "at": at})
            taken[w["event_slug"]] += stake
    return put, keep


def on_gamma(client: PolymarketClient, rows: list[dict]) -> dict[str, dict]:
    """What Polymarket says now of these bets' markets, by condition: the start, whether it is settled, what it paid."""
    codes, conds = catalogue.sport_codes(client), sorted({r["condition_id"] for r in rows})
    return {p["condition_id"]: p for i in range(0, len(conds), 40)
            for p in (catalogue.parse_market(m, codes) for m in client.gamma_markets(conds[i:i + 40]))}


def mark_fills(conn, tape: Tape, rows: list[dict], until: int) -> Counter:
    """What the trades since each standing buy went in did to it."""
    out = Counter()
    for r in rows:
        if r["token_id"] in tape.place:
            got = fills(*tape.against(*tape.place[r["token_id"]], int(r["order_at"].timestamp()), until), r["order_price"],
                        r["order_ahead"], r["order_stake"])
            for w in WAYS:
                if got[w] is not None and r[f"{w}_at"] is None:
                    conn.execute(FILL_SQL.format(w=w), (got[w], r["token_id"]))
                    out[w] += 1
    conn.commit()
    return out


def paper(conn, client: PolymarketClient, calls: Calls | None) -> dict:
    """A scan's paper bets: what the standing buys got since the last scan, then each one left, moved to the best bid or taken
    off, and the new ones. Without a forecast they all come off, as nothing backs them."""
    prm = settings(conn)
    rows = {r["token_id"]: r for r in conn.execute(STANDING_SQL)}
    conn.commit()
    out, put, keep = {"forecast": "none"}, [], []
    if calls is not None:
        out = {"calls": int(np.isfinite(calls.cents).sum()), "filled": dict(mark_fills(conn, calls.tape, list(rows.values()), calls.at))}
        # A buy in a game that turns out to have begun is left as it is: grade reads what it got before the real start.
        gone = [r for r in rows.values() if r["token_id"] not in calls.tape.place]
        now = on_gamma(client, gone) if gone else {}
        for r in gone:
            if r["condition_id"] in now and began_early(r["game_start"], now[r["condition_id"]]["game_start"]):
                conn.execute(EARLY_SQL, {"start": now[r["condition_id"]]["game_start"], "token": r["token_id"]})
        conn.commit()
    if calls is not None and prm["forecast_bets"]:
        want = wanted(calls, prm)
        # A buy the price has traded below has filled however it was in line: there is nothing left to follow. What has filled
        # for the first in line counts toward its game's cap.
        done = {r["token_id"] for r in conn.execute("SELECT token_id FROM forecast_bets WHERE below_at IS NOT NULL AND game_start > now()")}
        want = [w for w in want if w["token_id"] not in done]
        filled = {r["event_slug"]: float(r["s"]) for r in conn.execute(
            """SELECT event_slug, sum(touch_stake) s FROM forecast_bets WHERE touch_at IS NOT NULL AND game_start > now()
               AND NOT (token_id = ANY(%s)) GROUP BY event_slug""", ([w["token_id"] for w in want],))}
        conn.commit()
        books = {str(b.get("asset_id")): b for b in client.books([w["token_id"] for w in want])}
        put, keep = orders(want, books, rows, filled, prm, int(time.time()))
    with conn.cursor() as cur:
        cur.execute("""UPDATE forecast_bets SET order_at = NULL, updated_at = now()
                       WHERE order_at IS NOT NULL AND game_start > now() AND NOT (token_id = ANY(%s))""",
                    ([w["token_id"] for w in put + keep],))
        off = cur.rowcount
        if put:
            cur.executemany(ORDER_SQL, put)
        if keep:
            cur.executemany(KEEP_SQL, keep)
    conn.commit()
    return {**out, "new": sum(w["token_id"] not in rows for w in put), "moved": sum(w["token_id"] in rows for w in put), "left": len(keep),
            "taken_off": off}


GRADE_SQL = """
SELECT * FROM forecast_bets WHERE graded_at IS NULL AND game_start BETWEEN now() - interval '14 days' AND now() - interval '5 minutes'
ORDER BY close_price IS NOT NULL, game_start, token_id LIMIT %s
"""


def grade(conn, client: PolymarketClient, limit: int = 400) -> dict:
    """After the start: what the last standing buy got, and the last midpoint before the start; then the result, once Polymarket
    has settled the market. A game moved to a later start isn't over: it waits for that one. One that began before the start we
    had is read at its real start."""
    rows = conn.execute(GRADE_SQL, (limit,)).fetchall()
    conn.commit()
    if not rows:
        return {"open": 0}
    now, out, due = on_gamma(client, rows), Counter(open=len(rows)), []
    for r in rows:
        p = now.get(r["condition_id"])
        if p is None or r["token_id"] not in p["token_ids"]:
            continue
        if began_early(r["game_start"], p["game_start"]):
            r = conn.execute(EARLY_SQL, {"start": p["game_start"], "token": r["token_id"]}).fetchone()
            out["began early"] += 1
        if p["game_start"] and p["game_start"] > r["game_start"] + timedelta(minutes=30):
            conn.execute("UPDATE forecast_bets SET game_start = %s, close_price = NULL, updated_at = now() WHERE token_id = %s",
                         (p["game_start"], r["token_id"]))
            out["moved"] += 1
        elif r["close_price"] is None:
            due.append((r, p))
        elif p["payouts"]:
            conn.execute("UPDATE forecast_bets SET payout = %s, graded_at = now(), updated_at = now() WHERE token_id = %s",
                         (p["payouts"][p["token_ids"].index(r["token_id"])], r["token_id"]))
            out["graded"] += 1
    conn.commit()
    if due:
        markets = [{"cond": c, "tokens": p["token_ids"], "gs": int(r["game_start"].timestamp()), "sport": r["sport"]}
                   for c, (r, p) in {r["condition_id"]: (r, p) for r, p in due}.items()]
        tape = Tape(markets, forecast_feed.trades(client, markets))
        out.update({f"filled {w}": n for w, n in mark_fills(conn, tape, [r for r, _ in due if r["order_at"]], int(time.time())).items()})
        for r, p in due:
            close = tape.close(*tape.place[r["token_id"]])
            if close is not None:
                paid = p["payouts"][p["token_ids"].index(r["token_id"])] if p["payouts"] else None
                conn.execute("""UPDATE forecast_bets SET close_price = %s, payout = %s, updated_at = now(),
                                graded_at = CASE WHEN %s::real IS NOT NULL THEN now() END WHERE token_id = %s""", (close, paid, paid, r["token_id"]))
                out["closed"] += 1
        conn.commit()
    return dict(out)


# ---- the record ------------------------------------------------------------------------------------------------------------------------

def line(rows: list[dict]) -> dict:
    """Cents a share to the close and to the result, with errors by game, and the P&L. rows: close, price, payout, stake, game."""
    from .rulerecord import clustered
    rows = [r for r in rows if r["close"] is not None and r["price"]]
    done = [r for r in rows if r["payout"] is not None and r["payout"] != .5]
    clv, clv_se, games = clustered([100 * (float(r["close"]) - float(r["price"])) for r in rows], [r["game"] for r in rows])
    won, won_se, _ = clustered([100 * (float(r["payout"]) - float(r["price"])) for r in done], [r["game"] for r in done])
    return {"bets": len(rows), "games": games, "clv": clv, "clv_se": clv_se, "won": won, "won_se": won_se,
            "staked": sum(float(r["stake"] or 0) for r in done),
            "pnl": sum(float(r["stake"] or 0) * (float(r["payout"]) / float(r["price"]) - 1) for r in done)}


def record(conn) -> dict[str, dict]:
    """The forecast's own paper bets, counted as filled each of the three ways, and the sides that pass all of Hasan's rules, by
    what the call said of them (check, whether it had a say yet or not; the ones it stopped are followed as if they had been
    bet)."""
    out = {}
    for w, name in zip(WAYS, ("first in line", "behind the line there", "last in line")):
        out[f"its own bets, {name}"] = line(conn.execute(
            f"""SELECT close_price AS close, payout, {w}_price AS price, {w}_stake AS stake, event_slug AS game FROM forecast_bets
                WHERE {w}_at IS NOT NULL""").fetchall())
    from .rules import settings as rule_settings
    prm, groups = rule_settings(conn), defaultdict(list)
    for r in conn.execute(
            """SELECT r.close_price AS close, r.payout, r.my_price AS price, CASE WHEN r.verdict = 'BET' THEN r.stake ELSE least(r.kelly_stake, %s) END AS stake,
                      r.game_key AS game, x.call_cents, x.call_volume, x.call_quiet, m.sport, m.market_type, m.event_slug
               FROM rule_picks r JOIN rule_extras x USING (token_id) JOIN markets m ON m.condition_id = r.condition_id
               WHERE (r.verdict = 'BET' OR r.check_code IN ('call', 'no_call')) AND r.filled AND x.call_at IS NOT NULL""",
            (prm["rule_max_game_units"] * prm["unit"],)).fetchall():
        call = None if r["call_volume"] is None else {
            "cents": r["call_cents"], "volume": r["call_volume"], "quiet": math.inf if r["call_quiet"] is None else r["call_quiet"]}
        groups[check(call, prm)[0] if forecast_feed.reads(r["sport"], r["market_type"], r["event_slug"]) else "unread"].append(r)
    conn.commit()
    for name, code in (("call for", None), ("call against", "call"), ("no call", "no_call"), ("a kind it doesn't read", "unread")):
        out[f"the rules' bets, {name}"] = line(groups[code])
    return out


def print_record(conn) -> dict:
    def num(x, se):
        return "-" if x is None else f"{x:+.2f}" + (f" ±{1.96 * se:.2f}" if se is not None else "")
    out = record(conn)
    print(f"{'':42}{'filled':>7}{'games':>7}  {'to the close, c':>16}  {'to the result, c':>17}  {'P&L $':>8}   (± is the 95% range, by game)")
    for name, x in out.items():
        print(f"{name:42}{x['bets']:>7}{x['games']:>7}  {num(x['clv'], x['clv_se']):>16}  {num(x['won'], x['won_se']):>17}  {x['pnl']:>+8,.0f}")
    return out
