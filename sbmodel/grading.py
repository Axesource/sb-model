"""The paper log and its grading.

Logging (log_picks, after every card snapshot): every side the card shows with an edge goes into paper_picks once,
at that card's price, whatever the bet rule then. A side that meets the bet rule is a pick (a paper bet, with the
card's stake); one that doesn't is a watch, which is logged again as a pick, at the price then, the first time it
meets the rule. So the log is the same whichever rule ends up live, and any rule can be checked against it later.
A pick logged with no stake (the day's limit was used up, before Dec 15, or quarter Kelly had no edge then) is
logged again the same way, at the price then, the first time the card gives it a stake (Dec 15, Hasan).

Each entry gets the facts around it (enrich): the sportsbook line from ESPN (the opening line and the one when we
logged it, then the last one before the game), injury reports dated after the wallets bet, each team's record and
standing, Sigorum's view of the game, and the money our own proven winners ($500k+ lifetime sports profit) have on
each side. Each is reduced to agree / disagree / none with our side, so results can be split by it.

How a bet goes in (ask 6, since Dec 14): a resting buy for the card's stake at the best bid when it was logged,
cancelled at the start. Makers pay no fee, so its price and cost are that bid. It filled if the price traded down
to the bid after it was placed and before the start (from Polymarket's price history, as the shadow log and the
fast trigger test it; bid_through keeps the stricter test, a tick below the bid). One that never filled is no bet:
it is graded so its close and result are kept, but it has no CLV, ROI or P&L and the go-live gate leaves it out.
Before Dec 14 a bet took the ask: price was the taker's fill and cost added the fee. Watches (sides with an edge
below the bet rule) are never bets and stay priced at the taker's cost. taker_cost and clv_taker_pts keep what
taking the ask would have cost and got, for every bet, so the two ways in can be compared (dash.resting_bids).

Grading (grade, nightly and in the pre-game runs): after the start, the last Polymarket price before it (the close)
and CLV at our real entry price (the bid for a resting buy; the ask plus the taker fee before Dec 14); after the
result, ROI and the paper P&L.

Review (review): every 100 graded picks, one row in pick_reviews with that block's results out of sample and what
they would support changing. It changes nothing by itself: the push scale is fitted by the backtest's walk-forward,
and the agree / disagree factors aren't in the model yet, so a change needs both the block and everything before it
to back it.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone

from psycopg.types.json import Jsonb

from . import catalogue
from . import espn as E
from . import picks as P
from . import sigorum as S

log = logging.getLogger(__name__)

PROVEN_LIFETIME_USD = 500_000   # our own "proven bettors": all-time sports profit on Polymarket's leaderboard
PROVEN_MIN_USD = 500            # less money than this on the market says nothing
SIGORUM_MIN_PCT = 60            # an unpublished sharp-money side counts as Sigorum's view from this share
BLOCK = 100                     # graded picks per review
SNAPSHOT_HOURS = 14             # pre-game runs refresh the line, injuries and Sigorum for games this close


class Sources:
    """The outside sources, made on first use (tests pass fakes)."""

    def __init__(self, espn=None, sigorum=None):
        self._espn, self._sigorum = espn, sigorum

    @property
    def espn(self):
        if self._espn is None:
            self._espn = E.Espn()
        return self._espn

    @property
    def sigorum(self):
        if self._sigorum is None:
            self._sigorum = S.Sigorum()
        return self._sigorum


LOG_SQL = """
INSERT INTO paper_picks (token_id, condition_id, logged_at, game_start, sport, event_title, question, market_type,
                         line, outcome, game_key, is_pick, mode, stake, price, cost, mid, p_model, edge_pts,
                         confidence, max_price, shift, rule, backed_by, against, drivers, wallets_bet_at,
                         entry, bid, taker_cost, filled)
SELECT c.token_id, c.condition_id, now(), c.game_start_ts, c.sport, c.event_title, c.question, c.market_type,
       c.line, c.outcome, c.game_key, c.eligible, g.mode, c.stake,
       CASE WHEN r.rest THEN c.bid ELSE c.price END, CASE WHEN r.rest THEN c.bid ELSE c.cost END,
       c.mid, c.p_model, c.edge_pts, c.confidence, c.max_price, c.shift, c.rule, c.backed_by, c.against, d.drivers,
       d.bet_at, CASE WHEN r.rest THEN 'bid' ELSE 'ask' END, c.bid, c.cost, CASE WHEN r.rest THEN NULL ELSE true END
FROM dash.card c
CROSS JOIN dash.golive g
CROSS JOIN LATERAL (SELECT c.eligible AND c.entry = 'bid' AND coalesce(c.bid, 0) > 0 AS rest) r
LEFT JOIN LATERAL (
    SELECT jsonb_agg(jsonb_build_object(
               'name', p.name, 'wallet', p.wallet, 'role', p.role, 'rating', p.rating,
               'side', CASE WHEN p.token_id = c.token_id THEN 'for' ELSE 'against' END,
               'stake', p.stake, 'avg_price', p.avg_price, 'last_buy_at', p.last_buy_at)
             ORDER BY p.token_id <> c.token_id, abs(p.rating) DESC, p.name) AS drivers,
           max(p.last_buy_at::timestamptz) FILTER (
               WHERE (p.token_id = c.token_id AND p.role IN ('tail', 'light_tail'))
                  OR (p.token_id <> c.token_id AND p.role = 'fade')) AS bet_at
    FROM dash.positions_snap p
    WHERE p.condition_id = c.condition_id
) d ON true
WHERE c.edge_pts > 0 AND c.game_start_ts > now()
ON CONFLICT (token_id) DO UPDATE SET
    logged_at = EXCLUDED.logged_at, is_pick = true, mode = EXCLUDED.mode, stake = EXCLUDED.stake,
    price = EXCLUDED.price, cost = EXCLUDED.cost, mid = EXCLUDED.mid, p_model = EXCLUDED.p_model,
    edge_pts = EXCLUDED.edge_pts, confidence = EXCLUDED.confidence, max_price = EXCLUDED.max_price,
    shift = EXCLUDED.shift, rule = EXCLUDED.rule, backed_by = EXCLUDED.backed_by, against = EXCLUDED.against,
    drivers = EXCLUDED.drivers, wallets_bet_at = EXCLUDED.wallets_bet_at, entry = EXCLUDED.entry, bid = EXCLUDED.bid,
    taker_cost = EXCLUDED.taker_cost, filled = EXCLUDED.filled, enriched_at = NULL, updated_at = now()
WHERE paper_picks.graded_at IS NULL AND EXCLUDED.is_pick
  AND (NOT paper_picks.is_pick OR (paper_picks.stake = 0 AND EXCLUDED.stake > 0))
RETURNING token_id, (xmax = 0) AS inserted, is_pick
"""


def log_picks(conn, sources: Sources | None = None) -> dict:
    """Log the card (see the module doc), then look up the facts around each new entry."""
    try:
        rows = conn.execute(LOG_SQL).fetchall()
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    out = {"new": sum(1 for r in rows if r["inserted"]), "new_picks": sum(1 for r in rows if r["is_pick"]),
           "upgraded": sum(1 for r in rows if not r["inserted"])}
    if rows and sources is not None:
        out["enriched"] = enrich(conn, [r["token_id"] for r in rows], "at_pick", sources)
    return out


SHADOW_SQL = """
INSERT INTO card_shadow (run_at, token_id, condition_id, game_start, sport, market_type, outcome, mid, bid, ask,
                         fill, fill_worst, fill_usd, fill_ok, fee_rate, cost, s_raw, push_scale, p_model,
                         kelly_push_scale, p_kelly, edge_pts, min_edge_pts, eligible, tails_for,
                         fade_s, fades_hold, s_raw_top20, p_top20, edge_top20,
                         holds_for, hold_s, p_holds_half, edge_holds_half)
SELECT now(), b.token_id, b.condition_id, b.game_start_ts, b.sport, b.market_type, b.outcome, b.mid, b.best_bid,
       b.best_ask, b.fill, b.fill_worst, b.fill_usd, b.fill_ok, b.fee_rate, b.cost, b.s_raw, b.push_scale, b.p_model,
       b.kelly_push_scale, b.p_kelly, b.edge_pts, b.min_edge_pts, b.eligible, b.tails_for,
       b.fade_s, b.fades_hold, b.s_raw_top20, b.p_top20, b.edge_top20,
       b.holds_for, b.hold_s, b.p_holds_half, b.edge_holds_half
FROM dash.sides_scored b
WHERE (b.edge_pts >= 0 OR b.edge_top20 >= 0 OR b.edge_holds_half >= 0) AND b.game_start_ts > now()
ON CONFLICT (token_id, run_at) DO NOTHING
"""


def log_shadow(conn) -> int:
    """The shadow log (ask 5): every side the card shows with an edge, at every run, whatever the bet rule, with
    the taker's fill and the bid a resting buy would join, and what the paper switches need (ask 6): whether the
    fades hold the side, and the model with only the 20 best-rated tails (sides only it gives an edge are kept
    too); and since Dec 15 the holds backing it and the model with holds at half weight, the rule before then
    (sides only that rule gives an edge are kept too). Nothing is staked; card_shadow in schema.sql."""
    try:
        n = conn.execute(SHADOW_SQL).rowcount
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return n


def snapshot(conn, sources: Sources, hours: int = SNAPSHOT_HOURS) -> int:
    """The last look before each game: the book's line now, injuries, Sigorum and our proven winners."""
    ids = [r["token_id"] for r in conn.execute(
        """SELECT token_id FROM paper_picks WHERE graded_at IS NULL AND game_start > now()
           AND game_start < now() + make_interval(hours => %s) ORDER BY game_start""", (hours,))]
    return enrich(conn, ids, "last", sources) if ids else 0


def enrich(conn, token_ids: list[str], stage: str, sources: Sources) -> int:
    rows = conn.execute("SELECT * FROM paper_picks WHERE token_id = ANY(%s)", (token_ids,)).fetchall()
    conn.commit()
    done = 0
    for r in rows:
        try:
            upd = facts(conn, r, stage, sources)
        except Exception as e:  # one pick's lookups failing never stops the run
            log.warning("facts for %s (%s): %s", r["token_id"], r["event_title"], e)
            conn.rollback()
            continue
        cols = list(upd)
        conn.execute(f"UPDATE paper_picks SET {', '.join(f'{c} = %s' for c in cols)}, enriched_at = now(),"
                     " updated_at = now() WHERE token_id = %s",
                     [Jsonb(upd[c]) if isinstance(upd[c], (dict, list)) else upd[c] for c in cols] + [r["token_id"]])
        conn.commit()
        done += 1
    return done


def _stamp(stage: dict | None, side, home_away) -> dict | None:
    if not stage:
        return None
    out = dict(stage)
    out["at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    p = E.side_prob(stage, side, home_away)
    if p is not None:
        out["p"] = round(p, 4)
    return out


def facts(conn, r: dict, stage: str, sources: Sources) -> dict:
    side = E.our_side(r["market_type"], r["question"], r["outcome"])
    gs = r["game_start"]
    now = datetime.now(timezone.utc)
    started = gs <= now
    upd: dict = {}

    # The game on ESPN: the book's line, injuries and what's at stake.
    game = sources.espn.find_game(r["sport"], r["event_title"] or "", gs) if r["sport"] in E.LEAGUES else None
    if game:
        team = E.our_team(game, side)
        ha = team["home_away"] if team else None
        book = dict(r["book"] or {})
        odds = game.get("odds")
        if odds and not started:
            book["provider"] = odds.get("provider")
            if stage == "at_pick" or "open" not in book:
                book["open"] = _stamp(odds["open"], side, ha)
            if stage == "at_pick" or "at_pick" not in book:
                book["at_pick"] = _stamp(odds["now"], side, ha)
            if stage == "last":
                book["last"] = _stamp(odds["now"], side, ha)
        upd["book"] = book
        upd["line_before_view"] = E.move(book.get("open"), book.get("at_pick"), side, ha)
        upd["line_after_view"] = E.move(book.get("at_pick"), book.get("last"), side, ha)
        upd["line_text"] = line_text(book, side, team)
        upd["espn"] = {"league": game["league"], "event_id": game["event_id"], "start": game["start"],
                       "teams": [{k: t[k] for k in ("id", "name", "home_away", "record")} for t in game["teams"]],
                       "our_team": team["name"] if team else None}
        if not started:
            news = E.injury_news(sources.espn.injuries(r["sport"]), game, side, r["wallets_bet_at"], gs)
            if r["sport"] in E.INJURY_SPORTS:
                upd["injuries"] = news["teams"]
                upd["injury_view"] = news["view"]
            if not r["stakes_text"]:
                upd["stakes_text"] = E.stakes_text(sources.espn, game)

    # Sigorum's view: its published pick, or where its sharp money is.
    sv = sources.sigorum.view(r["event_title"] or "", gs)
    if sv:
        theirs = S.side_of(sv.get("side"), E.teams_of(r["event_title"] or ""))
        counts = sv.get("published") or (sv.get("sharp_pct") or 0) >= SIGORUM_MIN_PCT
        upd["sigorum"] = sv
        upd["sigorum_view"] = S.agreement(side, theirs) if counts else "none"

    # Our own proven winners' money on each side of this market.
    upd.update(proven(conn, r["condition_id"], r["token_id"]))
    return upd


def line_text(book: dict, side: dict | None, team: dict | None) -> str | None:
    if not side:
        return None
    if side["kind"] == "total":
        what = "total"
    elif side["kind"] == "draw":
        what = "no draw" if side["negate"] else "draw"
    elif team:
        what = (f"{team['name']} not to win" if side["negate"] else f"{team['name']} to win")
    else:
        return None
    ha = team["home_away"] if team else None
    steps = [(k, label) for k, label in (("open", "at open"), ("at_pick", "at our pick"), ("last", "before the game"))]
    parts = [f"{d} {label}" for k, label in steps if (d := E.describe_stage(book.get(k), side, ha))]
    if not parts:
        return None
    who = book.get("provider") or "Sportsbook"
    return f"{who}, {what}: " + " → ".join(parts)


def proven(conn, condition_id: str, token_id: str) -> dict:
    rows = conn.execute(
        """SELECT t.token_id, sum(p.buy_usdc)::float8 AS usd, count(*)::int AS wallets
           FROM tokens t JOIN picks p ON p.token = t.id JOIN sources s ON s.id = p.wallet_id
           WHERE t.condition_id = %s AND s.lb_pnl >= %s AND p.buy_usdc >= 5 AND p.sell_shares < 0.5 * p.buy_shares
           GROUP BY t.token_id""", (condition_id, PROVEN_LIFETIME_USD)).fetchall()
    conn.commit()
    ours = sum(r["usd"] for r in rows if r["token_id"] == token_id)
    other = sum(r["usd"] for r in rows if r["token_id"] != token_id)
    info = {"for_usd": round(ours), "against_usd": round(other),
            "wallets_for": sum(r["wallets"] for r in rows if r["token_id"] == token_id),
            "wallets_against": sum(r["wallets"] for r in rows if r["token_id"] != token_id)}
    total = ours + other
    view = "none"
    if total >= PROVEN_MIN_USD:
        share = ours / total
        view = "agree" if share >= 0.6 else "disagree" if share <= 0.4 else "none"
    return {"proven": info, "proven_view": view}


# ---- grading ------------------------------------------------------------------------------------------------

def close_price(client, token_id: str, gs: datetime) -> float | None:
    """The last Polymarket price before the start, from the six hours before it (whole buckets: see
    sbmodel.picks.READING)."""
    g = int(gs.timestamp())
    return P.price_at(P.read_history(client, token_id, g - 6 * 3600, g)[2], g - 1)


def grade(conn, client, sources: Sources | None = None) -> dict:
    # Ungraded picks whose game has started, and picks graded in the last 3 days whose game Polymarket now says
    # started earlier than the time they were graded at (see STARTED_EARLY): those are graded again.
    rows = conn.execute(
        """SELECT pp.*, t.outcome_index FROM paper_picks pp LEFT JOIN tokens t ON t.token_id = pp.token_id
           WHERE pp.game_start < now() - interval '5 minutes'
             AND (pp.graded_at IS NULL
                  OR (pp.graded_at > now() - interval '3 days' AND EXISTS (
                      SELECT 1 FROM markets m WHERE m.condition_id = pp.condition_id
                         AND m.game_start < pp.game_start - %s AND m.game_start >= pp.game_start - %s)))
           ORDER BY pp.game_start""", (STARTED_EARLY, STARTED_EARLY_MAX)).fetchall()
    conn.commit()
    out = {"open": len(rows), "closes": 0, "results": 0, "graded": 0, "bids_filled": 0, "bids_missed": 0}
    if not rows:
        out["reviews"] = review(conn)
        return out
    now = datetime.now(timezone.utc)
    stale = {r["condition_id"] for r in rows if r["game_start"] < now - timedelta(hours=2)}
    if stale:
        try:
            catalogue.ensure_markets(conn, client, stale, refresh_unsettled=True)
        except Exception as e:
            log.warning("refreshing results: %s", e)
            conn.rollback()
    payouts = _payouts(conn, [r["token_id"] for r in rows])
    starts = {s["token_id"]: s["game_start"] for s in conn.execute(
        """SELECT t.token_id, m.game_start FROM tokens t JOIN markets m ON m.condition_id = t.condition_id
           WHERE t.token_id = ANY(%s)""", ([r["token_id"] for r in rows],))}
    conn.commit()
    for r in rows:
        payout = payouts.get(r["token_id"])
        moved = starts.get(r["token_id"])
        if moved is not None and r["game_start"] - STARTED_EARLY_MAX <= moved < r["game_start"] - STARTED_EARLY:
            r = _postpone(conn, r, moved, why="started earlier")
            out["started_early"] = out.get("started_early", 0) + 1
        if payout is None and moved is not None and moved > r["game_start"] + POSTPONED:
            r = _postpone(conn, r, moved)
            out["postponed"] = out.get("postponed", 0) + 1
            if moved > now - timedelta(minutes=5):
                continue
        if payout is not None:
            out["results"] += 1
        if r["entry"] == "bid":
            upd = _grade_bid(conn, client, r, payout)
            if r["close_price"] is None and upd["close_price"] is not None:
                out["closes"] += 1
                out["bids_filled" if upd["filled"] else "bids_missed"] += 1
        else:
            upd = _grade_taker(conn, client, r, payout)
            if r["close_price"] is None and upd["close_price"] is not None:
                out["closes"] += 1
        done = upd["close_price"] is not None and payout is not None
        if done and sources is not None and not (r["sigorum"] or {}).get("published"):
            # Sigorum may have published its pick after our last look: its page still shows it after the game.
            try:
                sv = sources.sigorum.view(r["event_title"] or "", r["game_start"])
                if sv and sv.get("published"):
                    side = E.our_side(r["market_type"], r["question"], r["outcome"])
                    upd["sigorum"] = Jsonb(sv)
                    upd["sigorum_view"] = S.agreement(side, S.side_of(sv.get("side"), E.teams_of(r["event_title"])))
            except Exception as e:
                log.warning("sigorum after %s: %s", r["event_title"], e)
        cols = list(upd)
        conn.execute(f"UPDATE paper_picks SET {', '.join(f'{c} = %s' for c in cols)},"
                     " graded_at = CASE WHEN %s THEN now() END, updated_at = now() WHERE token_id = %s",
                     [upd[c] for c in cols] + [done, r["token_id"]])
        conn.commit()
        out["graded"] += done
    out["reviews"] = review(conn)
    return out


# A game Polymarket moved this much later was postponed: the market stays open for the new date, so the bet stands
# and is graded then. One it refunds at 50/50 instead (cancelled, or not played in time) grades as void (payout 0.5):
# out of the record, CLV and calibration (dash.golive), with what the refund paid kept in P&L.
POSTPONED = timedelta(hours=3)
# A game Polymarket says started earlier than the time a pick was logged with (a tennis match brought forward, Dec 16:
# Demin's, logged for 04:00 UTC, started by 03:40 and was over by 04:00, so its "close" was the result) is graded at
# the earlier start, even when it was graded already, within 3 days; a move of more than 12 hours is left alone.
STARTED_EARLY = timedelta(minutes=1)
STARTED_EARLY_MAX = timedelta(hours=12)
# A resting buy whose close reads as a result (2c or less, 98c or more) from a price between 10c and 90c when it was
# logged was read in play: the game began before any start we know of. Its fill can't be told either, so it counts
# as never filled: no bet, out of the record.
IN_PLAY_CLOSE = 0.02


def _postpone(conn, r: dict, start: datetime, why: str = "postponed") -> dict:
    """Move a logged pick to its game's new start, and forget what was read and graded at the old one (the close,
    whether a resting bid filled, the result's ROI and P&L), so it is graded at the new start's close."""
    log.info("%s: %s, %s -> %s", why, r["event_title"], r["game_start"], start)
    conn.execute("""UPDATE paper_picks SET game_start = %s, close_price = NULL, clv_pts = NULL, clv_price_pts = NULL,
                        clv_taker_pts = NULL, bid_touched = NULL, bid_through = NULL,
                        filled = CASE WHEN entry = 'bid' THEN NULL ELSE filled END, roi = NULL, pnl = NULL,
                        graded_at = NULL, updated_at = now()
                    WHERE token_id = %s""", (start, r["token_id"]))
    conn.commit()
    return {**r, "game_start": start, "close_price": None, "bid_touched": None, "bid_through": None,
            "filled": None if r["entry"] == "bid" else r["filled"], "graded_at": None}


def _grade_taker(conn, client, r: dict, payout) -> dict:
    """A bet that took the ask (before Dec 14), or a watch: graded at its cost, the ask plus the taker fee."""
    close = r["close_price"]
    if close is None:
        try:
            close = close_price(client, r["token_id"], r["game_start"])
            if close is None:  # nothing traded on our side late: the other side's close, mirrored
                other = conn.execute("SELECT token_id FROM tokens WHERE condition_id = %s AND token_id <> %s",
                                     (r["condition_id"], r["token_id"])).fetchall()
                conn.commit()
                if len(other) == 1:
                    c2 = close_price(client, other[0]["token_id"], r["game_start"])
                    close = round(1 - c2, 4) if c2 is not None else None
        except Exception as e:
            log.warning("close for %s: %s", r["token_id"], e)
            conn.rollback()
    cost = float(r["cost"])
    upd = {"close_price": close,
           "clv_pts": round(100 * (close - cost), 3) if close is not None else None,
           "clv_price_pts": round(100 * (close - float(r["price"])), 3) if close is not None else None,
           "payout": payout,
           "roi": round(payout / cost - 1, 5) if payout is not None else None}
    upd["clv_taker_pts"] = upd["clv_pts"]
    upd["pnl"] = round(float(r["stake"] or 0) * upd["roi"], 2) if upd["roi"] is not None else None
    return upd


def tick(price: float) -> float:
    """Polymarket's price step: a cent, or a tenth of one below 4c and above 96c."""
    return 0.001 if price < 0.04 or price > 0.96 else 0.01


def _grade_bid(conn, client, r: dict, payout) -> dict:
    """A resting buy at the bid (see the module doc): did it fill before the start, the close, then the result. The
    fill and the close come from one read of the side's prices, from when the bid went in to the start."""
    close, touched, through = r["close_price"], r["bid_touched"], r["bid_through"]
    bid = float(r["bid"])
    if close is None:
        end = int(r["game_start"].timestamp())
        placed = int(r["logged_at"].timestamp())
        try:
            pts = _side_history(conn, client, r["token_id"], r["condition_id"], placed - 60, end)
        except Exception as e:
            log.warning("prices for %s: %s", r["token_id"], e)
            conn.rollback()
            pts = []
        close = _close_of(pts, end)
        if close is not None:
            touched = bool(bid_filled(pts, placed, end, bid))
            through = bool(bid_filled(pts, placed, end, bid - tick(bid)))
    mid = float(r["mid"]) if r.get("mid") is not None else bid
    in_play = close is not None and 0.10 <= mid <= 0.90 and (
        float(close) <= IN_PLAY_CLOSE or float(close) >= 1 - IN_PLAY_CLOSE)
    if in_play:
        log.warning("close read in play for %s (%s): %s, logged at %s", r["event_title"], r["outcome"], close, mid)
    filled = (bool(touched) and not in_play) if close is not None else None
    taker = r["taker_cost"]
    upd = {"close_price": close, "bid_touched": touched, "bid_through": through, "filled": filled,
           "clv_taker_pts": round(100 * (close - float(taker)), 3) if close is not None and taker is not None else None,
           "clv_pts": round(100 * (close - bid), 3) if filled else None,
           "clv_price_pts": round(100 * (close - bid), 3) if filled else None,
           "payout": payout,
           "roi": round(payout / bid - 1, 5) if filled and payout is not None else None}
    if filled:
        upd["pnl"] = round(float(r["stake"] or 0) * upd["roi"], 2) if upd["roi"] is not None else None
    else:
        upd["pnl"] = 0.0 if filled is False else None  # never filled: no bet, nothing won or lost
    return upd


def bid_filled(points: list[tuple[int, float]], since: int, gs: int, bid: float | None) -> bool | None:
    """A resting buy at bid, placed at since, counts as filled if the price traded at or below it before the start
    (as the fast trigger grades its resting orders). Polymarket's price history is sampled (each minute for about
    a week), so this is generous: the book recorder keeps every trade for a stricter test."""
    if bid is None:
        return None
    seen = [p for t, p in points if since < t < gs]
    return any(p <= bid + 1e-9 for p in seen) if seen else None


OPEN_FILLS_SQL = """
SELECT 'rule_picks' AS log, token_id, condition_id, decided_at AS placed_at, my_price AS bid, game_start FROM rule_picks
WHERE verdict = 'BET' AND graded_at IS NULL AND game_start > now()
UNION ALL
SELECT 'paper_picks', token_id, condition_id, logged_at, bid, game_start FROM paper_picks
WHERE is_pick AND entry = 'bid' AND bid IS NOT NULL AND graded_at IS NULL AND game_start > now()
ORDER BY game_start, token_id, log
"""


def check_open_fills(conn, client, now: int | None = None) -> dict:
    """The resting buys on games still to come, Hasan's rules' bets and the old card's: has the price traded down to
    the bid since the order went in? The test grading makes at the start (bid_filled, on the side's minute prices),
    on what has traded so far, so the bets sheet can show an order as filled or still resting, with the lowest price
    since (Dec 16, Hasan asked which orders had filled). Once seen filled an order stays filled. Grading still decides
    the fill for good after the start, over the whole time to it."""
    rows = conn.execute(OPEN_FILLS_SQL).fetchall()
    conn.commit()
    now = int(datetime.now(timezone.utc).timestamp()) if now is None else now
    out = {"open": len(rows), "filled": 0, "resting": 0, "unread": 0}
    for r in rows:
        placed = int(r["placed_at"].timestamp())
        try:
            pts = _side_history(conn, client, r["token_id"], r["condition_id"], placed - 60, now)
        except Exception as e:
            log.warning("prices for %s: %s", r["token_id"], e)
            conn.rollback()
            out["unread"] += 1
            continue
        seen = [p for t, p in pts if placed < t < now]
        if not seen:  # nothing has traded since the order went in, or the read came back empty
            out["unread"] += 1
            continue
        touched = bool(bid_filled(pts, placed, now, float(r["bid"])))
        conn.execute(
            f"""UPDATE {r['log']} SET fill_seen = coalesce(fill_seen, false) OR %s,
                                     low_since = least(low_since, %s), fill_checked_at = now()
                WHERE token_id = %s AND graded_at IS NULL""", (touched, min(seen), r["token_id"]))
        conn.commit()
        out["filled" if touched else "resting"] += 1
    return out


SHADOW_DAYS = 10  # a shadow row with no close this long after its start is left ungraded


def _history(client, token_id: str, start: int, end: int) -> list[tuple[int, float]]:
    """Prices from start to the game's start (end), whole buckets only (see sbmodel.picks.READING): the bucket
    Polymarket stamps with the latest price would otherwise show the result, or the price in play, as the close and
    as a fill."""
    return P.read_history(client, token_id, start, end)[2]


def _close_of(points: list[tuple[int, float]], end: int) -> float | None:
    """The last price before the start, from the six hours before it (as the paper log's close)."""
    return P.price_at([p for p in points if p[0] >= end - 6 * 3600], end - 2)


def _side_history(conn, client, token_id: str, condition_id: str, start: int, end: int) -> list[tuple[int, float]]:
    """Our side's prices from start to the start of the game; if nothing traded on our side late, the other side's,
    mirrored."""
    pts = _history(client, token_id, start, end)
    if _close_of(pts, end) is not None:
        return pts
    other = conn.execute("SELECT token_id FROM tokens WHERE condition_id = %s AND token_id <> %s",
                         (condition_id, token_id)).fetchall()
    conn.commit()
    if len(other) == 1:
        alt = [(t, round(1 - p, 4)) for t, p in _history(client, other[0]["token_id"], start, end)]
        if _close_of(alt, end) is not None:
            return alt
    return pts


def _payouts(conn, token_ids: list[str]) -> dict:
    out = {r["token_id"]: r["payout"] for r in conn.execute(
        """SELECT t.token_id, m.payouts[t.outcome_index + 1] AS payout FROM tokens t
           JOIN markets m ON m.condition_id = t.condition_id
           WHERE t.token_id = ANY(%s) AND m.closed AND m.payouts IS NOT NULL""", (token_ids,))}
    conn.commit()
    return out


def grade_shadow(conn, client, limit: int = 2000) -> dict:
    """Grade the shadow log: the close, CLV taking the full stake (fee paid) and resting at the bid, whether that
    resting buy would have filled, then the result. Prices are read once a side, for all its runs."""
    rows = conn.execute(
        """SELECT id, token_id, condition_id, game_start, run_at, bid, cost, close_price, bid_filled
           FROM card_shadow
           WHERE graded_at IS NULL AND game_start < now() - interval '5 minutes'
             AND game_start > now() - make_interval(days => %s)
           ORDER BY game_start, token_id, run_at LIMIT %s""", (SHADOW_DAYS, limit)).fetchall()
    conn.commit()
    out = {"open": len(rows), "closes": 0, "graded": 0}
    if not rows:
        return out
    tokens = sorted({r["token_id"] for r in rows})
    payouts = _payouts(conn, tokens)
    now = datetime.now(timezone.utc)
    unsettled = {r["condition_id"] for r in rows
                 if r["game_start"] < now - timedelta(hours=2) and payouts.get(r["token_id"]) is None}
    if unsettled:  # the paper log's grading has usually refreshed these already
        try:
            catalogue.ensure_markets(conn, client, unsettled, refresh_unsettled=True)
            payouts = _payouts(conn, tokens)
        except Exception as e:
            log.warning("shadow results: %s", e)
            conn.rollback()
    by_token: dict[str, list[dict]] = {}
    for r in rows:
        by_token.setdefault(r["token_id"], []).append(r)
    for token, rs in by_token.items():
        end = int(rs[0]["game_start"].timestamp())
        pts = None
        if any(r["close_price"] is None for r in rs):
            try:
                start = min(int(r["run_at"].timestamp()) for r in rs) - 60
                pts = _side_history(conn, client, token, rs[0]["condition_id"], start, end)
            except Exception as e:
                log.warning("shadow prices for %s: %s", token, e)
                conn.rollback()
                continue
        payout = payouts.get(token)
        for r in rs:
            close, filled, bid = r["close_price"], r["bid_filled"], r["bid"]
            if close is None and pts:
                close = _close_of(pts, end)
                filled = bid_filled(pts, int(r["run_at"].timestamp()), end, bid)
                out["closes"] += close is not None
            done = close is not None and payout is not None
            conn.execute(
                """UPDATE card_shadow SET close_price = %s, clv_taker_pts = %s, clv_bid_pts = %s, bid_filled = %s,
                          payout = %s, graded_at = CASE WHEN %s THEN now() END WHERE id = %s""",
                (close, round(100 * (close - r["cost"]), 3) if close is not None else None,
                 round(100 * (close - bid), 3) if close is not None and bid is not None else None,
                 filled, payout, done, r["id"]))
            out["graded"] += done
        conn.commit()
    return out


# ---- the review every 100 graded picks ------------------------------------------------------------------------

FACTORS = (("sigorum_view", "Sigorum"), ("proven_view", "Proven winners ($500k+ lifetime)"),
           ("line_before_view", "Book line, open to our pick"), ("line_after_view", "Book line, our pick to the game"),
           ("injury_view", "Injury news after the wallets bet"))


def mean_se(xs: list[float]) -> tuple[float | None, float | None]:
    if not xs:
        return None, None
    m = sum(xs) / len(xs)
    if len(xs) < 2:
        return m, None
    var = sum((x - m) ** 2 for x in xs) / (len(xs) - 1)
    return m, math.sqrt(var / len(xs))


def _logit(p: float) -> float:
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def fit_scale(rows: list[dict], current: float = 1.0) -> dict | None:
    """The push scale k that best fits the results, p = σ(logit(market) + k × shift / current), with a 95%
    interval (likelihood ratio). The logged shift already has the current push scale in it, so k = current is the
    model as it is; below it the model pushes too hard, above it not hard enough."""
    pts = [(_logit(float(r["mid"])), float(r["shift"]) / current, float(r["payout"])) for r in rows
           if r["mid"] is not None and r["shift"] is not None and r["payout"] is not None and 0 < float(r["mid"]) < 1]
    if len(pts) < 30 or all(abs(s) < 1e-9 for _, s, _ in pts):
        return None

    def ll(k):
        tot = 0.0
        for a, s, y in pts:
            p = 1 / (1 + math.exp(-(a + k * s)))
            p = min(max(p, 1e-9), 1 - 1e-9)
            tot += y * math.log(p) + (1 - y) * math.log(1 - p)
        return tot

    grid = [i / 20 for i in range(0, 81)]  # 0 to 4
    lls = [ll(k) for k in grid]
    best = max(range(len(grid)), key=lambda i: lls[i])
    inside = [grid[i] for i in range(len(grid)) if lls[i] >= lls[best] - 1.92]
    return {"k": grid[best], "low": min(inside), "high": max(inside), "n": len(pts)}


def summarize(rows: list[dict]) -> dict:
    clv, clv_se = mean_se([float(r["clv_pts"]) for r in rows if r["clv_pts"] is not None])
    roi, roi_se = mean_se([float(r["roi"]) for r in rows if r["roi"] is not None])
    won = [float(r["payout"]) for r in rows if r["payout"] is not None]
    pm = [float(r["p_model"]) for r in rows if r["payout"] is not None]
    mk = [float(r["mid"]) for r in rows if r["payout"] is not None and r["mid"] is not None]
    n = len(won)
    cal_se = math.sqrt(sum(p * (1 - p) for p in pm)) / n if n else None
    out = {"n": len(rows), "clv": clv, "clv_se": clv_se, "roi": roi, "roi_se": roi_se,
           "units": sum(float(r["roi"]) for r in rows if r["roi"] is not None),
           "won": sum(won) / n if n else None, "model": sum(pm) / n if n else None,
           "market": sum(mk) / len(mk) if mk else None, "cal_se": cal_se,
           "brier_model": sum((y - p) ** 2 for y, p in zip(won, pm)) / n if n else None}
    if mk and len(mk) == n:
        out["brier_market"] = sum((y - p) ** 2 for y, p in zip(won, mk)) / n
    return out


def splits(rows: list[dict]) -> dict:
    out = {}
    for col, _ in FACTORS:
        out[col] = {v: summarize([r for r in rows if (r[col] or "none") == v]) for v in ("agree", "disagree", "none")}
    return out


def review(conn) -> int:
    rows = conn.execute(
        """SELECT * FROM paper_picks WHERE is_pick AND graded_at IS NOT NULL AND coalesce(filled, true)
             AND payout <> 0.5  -- void: refunded at 50/50 (see dash.golive)
           ORDER BY game_start, token_id""").fetchall()
    done = {r["block"] for r in conn.execute("SELECT block FROM pick_reviews")}
    scale = conn.execute("SELECT value FROM model_params WHERE key = 'push_scale'").fetchone()
    conn.commit()
    current = float(scale["value"]) if scale else 1.0
    made = 0
    for k in range(1, len(rows) // BLOCK + 1):
        if k in done:
            continue
        block, before = rows[(k - 1) * BLOCK:k * BLOCK], rows[:(k - 1) * BLOCK]
        metrics = {"block": summarize(block), "before": summarize(before) if before else None,
                   "splits": splits(block), "splits_all": splits(before + block),
                   "push_scale": {"current": current, "block_fit": fit_scale(block, current),
                                  "all_fit": fit_scale(before + block, current)}}
        decision = decide(metrics, current)
        conn.execute("""INSERT INTO pick_reviews (block, n, first_game, last_game, metrics, decision)
                        VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (block) DO NOTHING""",
                     (k, len(block), block[0]["game_start"], block[-1]["game_start"], Jsonb(metrics, dumps=_dumps),
                      decision))
        conn.commit()
        made += 1
    return made


def _dumps(obj) -> str:
    import json
    return json.dumps(obj, default=str)


def decide(m: dict, current: float) -> str:
    """What the review supports. Nothing is changed here: see the module doc."""
    lines = []
    b = m["block"]
    if b["clv"] is not None and b["clv_se"]:
        lines.append(f"CLV {b['clv']:+.2f} ± {1.96 * b['clv_se']:.2f} points a pick over this block.")
    fit, pooled = m["push_scale"]["block_fit"], m["push_scale"]["all_fit"]
    if fit and pooled:
        outside = lambda f: not (f["low"] <= current <= f["high"])  # noqa: E731
        if outside(fit) and outside(pooled) and (fit["k"] - current) * (pooled["k"] - current) > 0:
            lines.append(f"Push scale: this block fits {fit['k']:.2f} ({fit['low']:.2f}-{fit['high']:.2f}) and all "
                         f"graded picks {pooled['k']:.2f}; both exclude the current {current:.2f}, so the results "
                         "support changing it. Left for the backtest's walk-forward, which sets it.")
        else:
            lines.append(f"Push scale: keep {current:.2f} (this block fits {fit['k']:.2f}, "
                         f"{fit['low']:.2f}-{fit['high']:.2f}).")
    for col, label in FACTORS:
        sb, sa = m["splits"][col], m["splits_all"][col]
        diffs = []
        for s in (sb, sa):
            a, d = s["agree"], s["disagree"]
            if a["n"] >= 20 and d["n"] >= 20 and a["clv"] is not None and d["clv"] is not None \
                    and a["clv_se"] and d["clv_se"]:
                diffs.append((a["clv"] - d["clv"], 1.96 * math.hypot(a["clv_se"], d["clv_se"])))
        if len(diffs) == 2 and all(abs(x) > ci for x, ci in diffs) and diffs[0][0] * diffs[1][0] > 0:
            word = "better" if diffs[0][0] > 0 else "worse"
            lines.append(f"{label}: picks it agreed with did {word} on CLV, in this block "
                         f"({diffs[0][0]:+.2f} ± {diffs[0][1]:.2f}) and overall ({diffs[1][0]:+.2f} ± "
                         f"{diffs[1][1]:.2f}). Worth a weight; not added without an out-of-sample test.")
    if len(lines) <= 2:
        lines.append("No change: nothing else clears the bar.")
    return " ".join(lines)
