"""The paper log, its grading and the go-live gate (asks 5 and 6), with ESPN and Sigorum answered from canned pages
shaped like the real ones (read on 2026-12-11)."""
import json
import math
import random
from datetime import datetime, timedelta, timezone

import pytest
from test_pipeline import FakeClient, _card_positions

from sbmodel import espn as E
from sbmodel import grading
from sbmodel import sigorum as S


# ---- ESPN and Sigorum, canned -------------------------------------------------------------------------------

def espn_event(start: datetime):
    iso = start.strftime("%Y-%m-%dT%H:%MZ")
    team = lambda i, loc, name, abbr: {"id": i, "location": loc, "name": name, "displayName": f"{loc} {name}",  # noqa
                                       "shortDisplayName": name, "abbreviation": abbr}
    return {
        "id": "401", "date": iso, "name": "San Antonio Spurs at Boston Celtics", "season": {"year": 2027, "type": 2},
        "competitions": [{
            "id": "401", "date": iso, "notes": [{"headline": "NBA Cup - Quarterfinal"}],
            "competitors": [
                {"id": "2", "homeAway": "home", "team": team("2", "Boston", "Celtics", "BOS"),
                 "records": [{"name": "overall", "summary": "14-10"}]},
                {"id": "24", "homeAway": "away", "team": team("24", "San Antonio", "Spurs", "SA"),
                 "records": [{"name": "overall", "summary": "16-8"}]}],
            "odds": [{
                "provider": {"id": "100", "name": "Draft Kings"}, "details": "SA -1.5", "overUnder": 221.5,
                "spread": 1.5,
                "moneyline": {"home": {"open": {"odds": "+105"}, "close": {"odds": "+110"}},
                              "away": {"open": {"odds": "-125"}, "close": {"odds": "-130"}}},
                "pointSpread": {"home": {"open": {"line": "+1.5", "odds": "-110"},
                                         "close": {"line": "+2.5", "odds": "-110"}},
                                "away": {"open": {"line": "-1.5", "odds": "-110"},
                                         "close": {"line": "-2.5", "odds": "-110"}}},
                "total": {"over": {"open": {"line": "o220.5", "odds": "-110"},
                                   "close": {"line": "o221.5", "odds": "-110"}},
                          "under": {"open": {"line": "u220.5", "odds": "-110"},
                                    "close": {"line": "u221.5", "odds": "-110"}}}}]}],
        "status": {"type": {"state": "pre"}}}


def sigorum_page(lead: str, h1: str, extra: str = "") -> str:
    return (f"<html><body><h1>{h1}</h1><p class=\"lead\">{lead}</p>{extra}"
            "<p class=\"upd\">From the scan at 2026-12-11 06:32 UTC</p></body></html>")


class Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body

    @property
    def text(self):
        return self._body


class FakeHttp:
    """Answers ESPN and Sigorum URLs from canned pages."""

    def __init__(self, start, bet_at):
        self.start, self.bet_at, self.urls = start, bet_at, []
        self.sigorum_lead = ("Spurs vs. Celtics (NBA · Basketball) starts soon. Proven bettors, the ones with a long, "
                             "profitable record, have about $2,322 of sharp money on Spurs, 64% of their money on this "
                             "market, at odds of 1.80 now. Sigorum has not published a pick on this match yet.")

    def get(self, url, params=None):
        self.urls.append(url)
        if url.endswith("/basketball/nba/scoreboard"):
            day = params["dates"]
            ok = day in {(self.start - timedelta(hours=5)).strftime("%Y%m%d"), self.start.strftime("%Y%m%d")}
            return Resp(200, {"events": [espn_event(self.start)] if ok else []})
        if url.endswith("/basketball/nba/injuries"):
            after = (self.bet_at + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%MZ")
            before = (self.bet_at - timedelta(days=2)).strftime("%Y-%m-%dT%H:%MZ")
            return Resp(200, {"injuries": [
                {"id": "2", "displayName": "Boston Celtics", "injuries": [
                    {"status": "Out", "date": after, "athlete": {"displayName": "Jaylen Brown"},
                     "shortComment": "Brown (knee) won't play."},
                    {"status": "Questionable", "date": after, "athlete": {"displayName": "Al Horford"}}]},
                {"id": "24", "displayName": "San Antonio Spurs", "injuries": [
                    {"status": "Out", "date": before, "athlete": {"displayName": "Old News"}}]}]})
        if "/basketball/nba/teams/" in url:
            summary = {"24": "2nd in Southwest Division", "2": "6th in Atlantic Division"}[url.rsplit("/", 1)[1]]
            return Resp(200, {"team": {"standingSummary": summary}})
        if url == S.SITEMAP:
            day = self.start.strftime("%Y-%m-%d")
            return Resp(200, "<urlset>"
                             f"<url><loc>https://sigorum.com/match/spurs-vs-celtics-{day}/</loc></url>"
                             f"<url><loc>https://sigorum.com/match/kings-vs-sharks-{day}/</loc></url>"
                             "</urlset>")
        if url.startswith("https://sigorum.com/match/spurs-vs-celtics-"):
            return Resp(200, sigorum_page(self.sigorum_lead, "Spurs vs. Celtics prediction: where the sharp money is"))
        return Resp(404, {})


def sources_for(start, bet_at):
    http = FakeHttp(start, bet_at)
    return grading.Sources(espn=E.Espn(http=http), sigorum=S.Sigorum(http=http)), http


# ---- pure functions -----------------------------------------------------------------------------------------

def test_espn_odds_and_line_moves():
    o = E.parse_odds(espn_event(datetime(2026, 12, 12, 1, tzinfo=timezone.utc))["competitions"][0]["odds"][0])
    assert o["provider"] == "Draft Kings"
    assert o["open"]["ml"] == {"home": 105, "away": -125} and o["now"]["ml"] == {"home": 110, "away": -130}
    assert o["open"]["spread"] == {"home": 1.5, "away": -1.5} and o["now"]["total"] == 221.5
    spurs = E.our_side("moneyline", "Spurs vs. Celtics", "Spurs")
    p0, p1 = E.side_prob(o["open"], spurs, "away"), E.side_prob(o["now"], spurs, "away")
    assert p0 == pytest.approx((125 / 225) / (125 / 225 + 100 / 205)) and p1 > p0
    assert E.move(o["open"], o["now"], spurs, "away") == "agree"
    assert E.move(o["open"], o["now"], E.our_side("moneyline", "", "Celtics"), "home") == "disagree"
    assert E.move(o["open"], o["now"], E.our_side("totals", "O/U 221.5", "Over"), None) == "agree"
    assert E.move(o["open"], o["now"], E.our_side("totals", "O/U 221.5", "Under"), None) == "disagree"
    # No moneyline: the spread moving to the team counts the same.
    a, b = {"ml": {}, "spread": {"away": -1.5}}, {"ml": {}, "spread": {"away": -2.5}}
    assert E.move(a, b, spurs, "away") == "agree"
    assert E.american("EVEN") == 100 and E.american("+110") == 110 and E.american("OFF") is None


def test_sides_titles_and_names():
    assert E.teams_of("Udinese Calcio vs. Frosinone Calcio - More Markets") == ["Udinese Calcio", "Frosinone Calcio"]
    assert E.teams_of("UFC 335: Angela Hill vs. Shanelle Dyer (Women's Strawweight, Early Prelims)") == \
        ["Angela Hill", "Shanelle Dyer"]
    assert E.teams_of("Akron Zips vs. Ohio State Buckeyes (W)") == ["Akron Zips", "Ohio State Buckeyes"]
    assert E.our_side("moneyline", "Will Udinese Calcio win on 2026-12-11?", "No") == \
        {"kind": "team", "team": "Udinese Calcio", "negate": True}
    assert E.our_side("moneyline", "Will Udinese Calcio vs. Frosinone Calcio end in a draw?", "Yes") == \
        {"kind": "draw", "negate": False}
    assert E.our_side("both_teams_to_score", "Both teams to score?", "Yes") is None
    assert E.name_score("Spurs", ["San Antonio Spurs", "Spurs", "San Antonio"]) == 1
    assert E.name_score("Arizona Wildcats", ["Kentucky Wildcats"]) == 0.5
    assert E.name_score("Udinese Calcio", ["Udinese"]) == 1


def test_sigorum_pages_and_agreement():
    published = sigorum_page(
        "Sigorum picked <b>BC Dubai -1.5</b> in Virtus Bologna vs. BC Dubai (Euroleague Basketball, 6 Nov 2026) at a "
        "price of 58.5¢, decimal odds 1.71. That price means the market gave it about a 58% chance. Proven bettors, "
        "the ones with a long, profitable record, had about $6,137 of sharp money on this side when we published it.",
        "Virtus Bologna vs. BC Dubai prediction: BC Dubai -1.5",
        "<section><table><tbody><tr><td>Market</td><td>Spread: BC Dubai (-1.5)</td></tr>"
        "<tr><td>Published</td><td>2026-11-06 16:19 UTC</td></tr></tbody></table></section>"
        "<h2>Final: pick won</h2>")
    v = S.parse_page(published)
    assert v["published"] and v["side"] == "BC Dubai -1.5" and v["price"] == pytest.approx(0.585)
    assert v["sharp_usd"] == 6137 and v["market"] == "Spread: BC Dubai (-1.5)" and v["result"] == "won"
    assert v["published_at"] == "2026-11-06 16:19 UTC"
    names = ["Virtus Bologna", "BC Dubai"]
    theirs = S.side_of(v["side"], names)
    assert theirs == {"kind": "team", "team": "BC Dubai", "negate": False}
    assert S.agreement({"kind": "team", "team": "BC Dubai", "negate": False}, theirs) == "agree"
    assert S.agreement({"kind": "team", "team": "Virtus Bologna", "negate": False}, theirs) == "disagree"
    assert S.agreement({"kind": "total", "over": True}, theirs) == "none"
    open_page = sigorum_page("Proven bettors have about $5,089 of sharp money on Udinese Calcio or draw, 100% of "
                             "their money on this market, at odds of 1.77 now.", "x: where the sharp money is")
    u = S.parse_page(open_page)
    assert not u["published"] and u["side"] == "Udinese Calcio or draw" and u["sharp_pct"] == 100
    field = S.side_of(u["side"], ["Udinese Calcio", "Frosinone Calcio"])
    assert field == {"kind": "team", "team": "Frosinone Calcio", "negate": True}
    assert S.agreement(E.our_side("moneyline", "Will Udinese Calcio win on 2026-12-11?", "Yes"), field) == "agree"
    assert S.agreement(E.our_side("moneyline", "Will Frosinone Calcio win on 2026-12-11?", "Yes"), field) == "disagree"
    assert S.side_of("Over 4.5", ["A", "B"]) == {"kind": "total", "over": True}


# ---- the log, the facts and the grade ---------------------------------------------------------------------

def _spurs_game(conn, start, bet_at, tails=3, extra_market=False, caps=0.01):
    # The stakes these tests check were worked out at a 1% cap a bet and a game; Hasan raised both to 5% on Dec 15
    # (caps=None keeps the 5%).
    if caps is not None:
        conn.execute("UPDATE model_params SET value = %s WHERE key IN ('max_bet_pct', 'max_game_pct')", (caps,))
    game = {"game_start_ts": start, "game_start": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "sport": "nba",
            "event_title": "Spurs vs. Celtics", "question": "Spurs vs. Celtics", "condition_id": "cS"}
    rows = [dict(game, outcome="Spurs", token_id="sA", wallet=f"w{i}", name=f"tail{i}", role="tail", rating=3.0,
                 stake=300, median_stake=100, avg_price=0.50, role_rank=i, last_buy_at=bet_at.isoformat())
            for i in range(tails)]
    if extra_market:
        tot = dict(game, question="Spurs vs. Celtics: O/U 221.5", condition_id="cT", market_type="totals")
        rows += [dict(tot, outcome="Over", token_id="tO", wallet=f"x{i}", name=f"over{i}", role="tail", rating=3.0,
                      stake=300, median_stake=100, avg_price=0.50, role_rank=10 + i, last_buy_at=bet_at.isoformat())
                 for i in range(tails)]
    _card_positions(conn, rows)
    books = [("sA", "cS", "Spurs"), ("sB", "cS", "Celtics")] + ([("tO", "cT", "Over"), ("tU", "cT", "Under")]
                                                                 if extra_market else [])
    for token, cond, outcome in books:
        conn.execute("INSERT INTO dash.sides_snap (token_id, condition_id, outcome, price, price_at, bid, ask,"
                     " volume_24h, book_at, fill_price, fill_worst, fill_usd, fill_at)"
                     " VALUES (%s, %s, %s, 0.50, now(), 0.50, 0.50, 5000, now(), 0.50, 0.50, 100, now())",
                     (token, cond, outcome))
    conn.commit()


def test_paper_log_facts_and_grading(conn):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start, bet_at = now + timedelta(hours=10), now - timedelta(hours=3)
    _spurs_game(conn, start, bet_at)
    src, http = sources_for(start, bet_at)
    out = grading.log_picks(conn, src)
    assert out == {"new": 1, "new_picks": 1, "upgraded": 0, "enriched": 1}
    p = conn.execute("SELECT * FROM paper_picks WHERE token_id = 'sA'").fetchone()
    # Three full tails at three times their stake: 0.35 in log-odds, 7.4 points of edge, a quarter Kelly over 1%.
    assert p["is_pick"] and p["stake"] == 100 and p["wallets_bet_at"] == bet_at
    assert p["p_model"] == pytest.approx(1 / (1 + math.exp(-0.35)), abs=1e-4) and p["mid"] == 0.5
    # The book moved to the Spurs from its open (-125 to -130), the Celtics lost a player after the wallets bet
    # (the Spurs' report is older), Sigorum's sharp money is 64% on the Spurs.
    assert p["espn"]["our_team"] == "San Antonio Spurs" and p["espn"]["event_id"] == "401"
    assert p["book"]["open"]["p"] < p["book"]["at_pick"]["p"] and p["line_before_view"] == "agree"
    assert p["line_after_view"] == "none" and p["line_text"].startswith("Draft Kings, San Antonio Spurs to win: ")
    assert p["injury_view"] == "agree"
    news = {t["team"]: [n["player"] for n in t["news"]] for t in p["injuries"]}
    assert news == {"Boston Celtics": ["Jaylen Brown"], "San Antonio Spurs": []}
    assert p["stakes_text"] == ("NBA Cup - Quarterfinal. Boston Celtics (14-10, 6th in Atlantic Division) vs "
                                "San Antonio Spurs (16-8, 2nd in Southwest Division)")
    assert p["sigorum"]["side"] == "Spurs" and p["sigorum"]["sharp_pct"] == 64 and p["sigorum_view"] == "agree"
    assert p["proven_view"] == "none" and p["proven"]["for_usd"] == 0
    # The bet rests a buy at the best bid (0.50), cancelled at the start: makers pay no fee, so the bid is its price
    # and cost. Taking the ask would have cost the fill plus the fee.
    taker = 0.5 + 0.05 * 0.25
    assert p["entry"] == "bid" and p["price"] == p["cost"] == p["bid"] == 0.5 and p["filled"] is None
    assert p["taker_cost"] == pytest.approx(taker, abs=1e-4)
    card = conn.execute("SELECT * FROM dash.card WHERE token_id = 'sA'").fetchone()
    assert card["status"] == "bet logged" and card["line_before_view"] == "agree" and card["sigorum_view"] == "agree"
    assert card["entry"] == "bid" and card["bid"] == 0.5

    # Before the game: the last look takes the book's line again.
    assert grading.snapshot(conn, src) == 1
    p = conn.execute("SELECT * FROM paper_picks WHERE token_id = 'sA'").fetchone()
    assert p["book"]["last"]["p"] == p["book"]["at_pick"]["p"] and p["line_after_view"] == "none"
    assert "before the game" in p["line_text"]

    # After the game: whether the bid filled and the close, from Polymarket's price history, and the result from
    # the market. The bid went in 5 hours before the start.
    conn.execute("UPDATE paper_picks SET game_start = date_trunc('second', now()) - interval '3 hours',"
                 " logged_at = date_trunc('second', now()) - interval '8 hours' WHERE token_id = 'sA'")
    conn.execute("""INSERT INTO markets (condition_id, question, event_title, sport, market_type, game_start, closed,
                                         payouts) VALUES ('cS', 'Spurs vs. Celtics', 'Spurs vs. Celtics', 'nba',
                                         'moneyline', now() - interval '3 hours', true, '{1,0}')""")
    conn.execute("INSERT INTO tokens (token_id, condition_id, outcome_index, outcome) VALUES"
                 " ('sA', 'cS', 0, 'Spurs'), ('sB', 'cS', 1, 'Celtics')")
    conn.commit()
    gs = int(conn.execute("SELECT extract(epoch FROM game_start)::bigint AS t FROM paper_picks").fetchone()["t"])

    class Prices(FakeClient):
        def price_history(self, token_id, start, end, bucket):
            # The window runs a bucket (a minute) past the start; only whole buckets are read (picks.READING).
            assert token_id == "sA" and end == gs + 60 and start == gs - 5 * 3600 - 60
            # The price came back to the bid once (0.50, not a tick below it), then rose to 0.57 by the start.
            return [{"timestamp": gs - 4 * 3600, "price": 0.50}, {"timestamp": gs - 3600, "price": 0.55},
                    {"timestamp": gs - 120, "price": 0.57}, {"timestamp": gs + 600, "price": 0.80}]

    res = grading.grade(conn, Prices(), src)
    assert res["graded"] == 1 and res["reviews"] == 0 and res["bids_filled"] == 1 and res["bids_missed"] == 0
    p = conn.execute("SELECT * FROM paper_picks WHERE token_id = 'sA'").fetchone()
    assert p["filled"] and p["bid_touched"] and p["bid_through"] is False
    # CLV and ROI at the bid, no fee; what taking the ask would have got is kept beside it.
    assert p["close_price"] == 0.57 and p["clv_pts"] == pytest.approx(7.0, abs=1e-3)
    assert p["clv_price_pts"] == pytest.approx(7.0, abs=1e-3) and p["payout"] == 1
    assert p["clv_taker_pts"] == pytest.approx(100 * (0.57 - taker), abs=1e-3)
    assert p["roi"] == pytest.approx(1.0, abs=1e-5) and p["pnl"] == pytest.approx(100.0, abs=0.01)
    assert p["graded_at"] is not None
    rb = {r["entry"]: r for r in conn.execute("SELECT * FROM dash.resting_bids").fetchall()}
    assert rb["bid"]["graded"] == 1 and rb["bid"]["fill_pct"] == 100 and rb["bid"]["fill_strict_pct"] == 0
    assert rb["bid"]["clv_filled"] == 7.0 and rb["bid"]["clv_taker_all"] == pytest.approx(100 * (0.57 - taker), abs=0.01)
    assert rb["bid"]["roi_filled_pct"] == 100 and rb["bid"]["pnl"] == 100
    g = {r["scope"]: r for r in conn.execute("SELECT * FROM dash.grading").fetchall()}
    assert g["Bets (met the bet rule)"]["graded"] == 1 and g["Bets (met the bet rule)"]["won_pct"] == 100
    splits = {(r["factor"], r["view"]): r["n"] for r in conn.execute("SELECT * FROM dash.grading_splits")}
    assert splits[("Sigorum", "agree")] == 1 and splits[("Injury news after the wallets bet", "agree")] == 1
    assert conn.execute("SELECT * FROM dash.calibration").fetchone()["n"] == 1
    log_row = conn.execute("SELECT * FROM dash.paper_log").fetchone()
    assert log_row["state"] == "graded" and log_row["injury_news"] == "Boston Celtics: Jaylen Brown Out"
    assert log_row["entry"] == "bid" and log_row["filled"] and log_row["bid"] == 0.5
    golive = conn.execute("SELECT * FROM dash.golive").fetchone()
    assert golive["mode"] == "paper" and golive["graded"] == 1 and golive["reason"].startswith("Paper: 1 of 200")
    assert golive["bids_graded"] == 1 and golive["bids_filled"] == 1
    # Nothing left to grade.
    assert grading.grade(conn, Prices(), src)["open"] == 0


def _settle_spurs(conn, hours_before=5):
    """The Spurs game started 3 hours ago and the Spurs won; the bet went in hours_before the start."""
    conn.execute("UPDATE paper_picks SET game_start = date_trunc('second', now()) - interval '3 hours',"
                 " logged_at = date_trunc('second', now()) - interval '3 hours' - make_interval(hours => %s)",
                 (hours_before,))
    conn.execute("""INSERT INTO markets (condition_id, question, event_title, sport, market_type, game_start, closed,
                                         payouts) VALUES ('cS', 'Spurs vs. Celtics', 'Spurs vs. Celtics', 'nba',
                                         'moneyline', now() - interval '3 hours', true, '{1,0}')""")
    conn.execute("INSERT INTO tokens (token_id, condition_id, outcome_index, outcome) VALUES"
                 " ('sA', 'cS', 0, 'Spurs'), ('sB', 'cS', 1, 'Celtics')")
    conn.commit()
    return int(conn.execute("SELECT extract(epoch FROM game_start)::bigint AS t FROM paper_picks").fetchone()["t"])


def test_a_bid_that_never_filled_is_no_bet(conn):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    _spurs_game(conn, now + timedelta(hours=10), now - timedelta(hours=3))
    assert grading.log_picks(conn)["new_picks"] == 1
    gs = _settle_spurs(conn)

    class Prices(FakeClient):
        def price_history(self, token_id, start, end, bucket):  # never back down to the bid (0.50)
            return [{"timestamp": gs - 4 * 3600, "price": 0.51}, {"timestamp": gs - 120, "price": 0.57},
                    {"timestamp": gs + 600, "price": 0.80}]

    res = grading.grade(conn, Prices())
    assert res["graded"] == 1 and res["bids_filled"] == 0 and res["bids_missed"] == 1
    p = conn.execute("SELECT * FROM paper_picks WHERE token_id = 'sA'").fetchone()
    # Graded, so its close and result are kept, but it never happened: no CLV, ROI or P&L at the bid.
    assert p["filled"] is False and p["bid_touched"] is False and p["close_price"] == 0.57 and p["payout"] == 1
    assert p["clv_pts"] is None and p["roi"] is None and p["pnl"] == 0
    assert p["clv_taker_pts"] == pytest.approx(100 * (0.57 - 0.5125), abs=1e-3)
    # The gate and the bets' grading leave it out; the resting-bid view counts it as a miss.
    g = conn.execute("SELECT * FROM dash.golive").fetchone()
    assert g["graded"] == 0 and g["bids_graded"] == 1 and g["bids_filled"] == 0
    scopes = {r["scope"]: r for r in conn.execute("SELECT * FROM dash.grading").fetchall()}
    assert "Bets (met the bet rule)" not in scopes and scopes["Every side logged with an edge"]["graded"] == 1
    rb = conn.execute("SELECT * FROM dash.resting_bids").fetchone()
    assert rb["entry"] == "bid" and rb["graded"] == 1 and rb["filled"] == 0 and rb["fill_pct"] == 0
    assert rb["clv_filled"] is None and rb["clv_taker_all"] == pytest.approx(5.75, abs=0.01)
    assert grading.review(conn) == 0  # reviews count bets that happened


def test_a_game_refunded_at_50_50_is_void(conn):
    # Polymarket refunds a cancelled or postponed game at 50/50: the bet is void. What the refund paid stays in P&L,
    # but it is no pick for the record, CLV, calibration or the go-live gate.
    now = datetime.now(timezone.utc).replace(microsecond=0)
    _spurs_game(conn, now + timedelta(hours=10), now - timedelta(hours=3))
    assert grading.log_picks(conn)["new_picks"] == 1
    gs = _settle_spurs(conn)
    conn.execute("UPDATE markets SET payouts = '{0.5,0.5}' WHERE condition_id = 'cS'")
    conn.commit()

    class Prices(FakeClient):
        def price_history(self, token_id, start, end, bucket):  # the bid (0.50) is reached
            return [{"timestamp": gs - 4 * 3600, "price": 0.50}, {"timestamp": gs - 120, "price": 0.57}]

    assert grading.grade(conn, Prices())["graded"] == 1
    p = conn.execute("SELECT * FROM paper_picks WHERE token_id = 'sA'").fetchone()
    assert p["payout"] == 0.5 and p["filled"] and p["pnl"] == 0  # bought at the 50c bid, refunded at 50c
    g = conn.execute("SELECT * FROM dash.golive").fetchone()
    assert g["graded"] == 0 and g["void_picks"] == 1 and g["pnl"] == 0
    b = {r["scope"]: r for r in conn.execute("SELECT * FROM dash.grading")}["Bets (met the bet rule)"]
    assert b["graded"] == 0 and b["void"] == 1 and b["won_pct"] is None and b["clv"] is None and b["pnl"] == 0
    assert conn.execute("SELECT state FROM dash.paper_log").fetchone()["state"].startswith("void")
    assert conn.execute("SELECT count(*) AS n FROM dash.calibration").fetchone()["n"] == 0
    assert grading.review(conn) == 0


def test_a_postponed_game_is_graded_at_its_new_start(conn):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    _spurs_game(conn, now + timedelta(hours=10), now - timedelta(hours=3))
    assert grading.log_picks(conn)["new_picks"] == 1
    _settle_spurs(conn)
    # Postponed two days, so Polymarket keeps the market open for the new date: the bet stands.
    conn.execute("UPDATE markets SET closed = false, payouts = NULL, game_start = now() + interval '2 days'"
                 " WHERE condition_id = 'cS'")
    conn.commit()
    res = grading.grade(conn, FakeClient())
    assert res["postponed"] == 1 and res["graded"] == 0
    p = conn.execute("SELECT * FROM paper_picks WHERE token_id = 'sA'").fetchone()
    assert p["graded_at"] is None and p["close_price"] is None and p["game_start"] > now + timedelta(days=1)
    assert conn.execute("SELECT state FROM dash.paper_log").fetchone()["state"] == "open"
    assert grading.grade(conn, FakeClient())["open"] == 0  # nothing to read before the new start


def test_a_game_that_started_earlier_is_graded_again_at_its_start(conn):
    """Dec 16, Demin: a match brought forward and decided before the start it was logged with. Graded at that start,
    its close reads as the result (in play), so the resting buy counts as never filled. Once Polymarket shows the
    earlier start, the pick is graded again there, once."""
    now = datetime.now(timezone.utc).replace(microsecond=0)
    _spurs_game(conn, now + timedelta(hours=10), now - timedelta(hours=3))
    assert grading.log_picks(conn)["new_picks"] == 1
    gs = _settle_spurs(conn)  # the Spurs won
    early = gs - 1800         # the game really began half an hour before

    class Prices(FakeClient):
        def price_history(self, token_id, start, end, bucket):
            pts = [(gs - 4 * 3600, 0.52), (early - 3600, 0.50), (early - 600, 0.53), (early + 600, 0.49),
                   (early + 1200, 0.99)]
            return [{"timestamp": ts, "price": p} for ts, p in pts]

    res = grading.grade(conn, Prices())
    assert res["graded"] == 1 and "started_early" not in res
    p = conn.execute("SELECT * FROM paper_picks WHERE token_id = 'sA'").fetchone()
    assert p["close_price"] == 0.99 and p["bid_touched"] and p["filled"] is False and p["pnl"] == 0
    assert p["clv_pts"] is None and conn.execute("SELECT graded FROM dash.golive").fetchone()["graded"] == 0

    conn.execute("UPDATE markets SET game_start = to_timestamp(%s) WHERE condition_id = 'cS'", (early,))
    conn.commit()
    res = grading.grade(conn, Prices())
    assert res["started_early"] == 1 and res["graded"] == 1
    p = conn.execute("SELECT * FROM paper_picks WHERE token_id = 'sA'").fetchone()
    assert int(p["game_start"].timestamp()) == early and p["graded_at"] is not None
    assert p["close_price"] == 0.53 and p["filled"] and p["clv_pts"] == pytest.approx(3.0)
    assert p["pnl"] == pytest.approx(float(p["stake"]))  # bought at 50c, won
    g = conn.execute("SELECT graded, clv FROM dash.golive").fetchone()
    assert g["graded"] == 1 and g["clv"] == 3.0
    assert grading.grade(conn, Prices())["open"] == 0  # graded at its real start: not again


def test_resting_bids_off_takes_the_ask(conn):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    _spurs_game(conn, now + timedelta(hours=10), now - timedelta(hours=3))
    conn.execute("UPDATE model_params SET value = 0 WHERE key = 'resting_bids'")
    conn.commit()
    assert conn.execute("SELECT entry FROM dash.card WHERE token_id = 'sA'").fetchone()["entry"] == "ask"
    assert grading.log_picks(conn)["new_picks"] == 1
    p = conn.execute("SELECT * FROM paper_picks WHERE token_id = 'sA'").fetchone()
    assert p["entry"] == "ask" and p["price"] == 0.5 and p["cost"] == pytest.approx(0.5125, abs=1e-4)
    assert p["filled"] is True and p["taker_cost"] == p["cost"]
    # Resting bids on again: the card still shows the logged bet as it went in.
    conn.execute("UPDATE model_params SET value = 1 WHERE key = 'resting_bids'")
    conn.commit()
    assert conn.execute("SELECT entry FROM dash.card WHERE token_id = 'sA'").fetchone()["entry"] == "ask"
    gs = _settle_spurs(conn)

    class Prices(FakeClient):
        def price_history(self, token_id, start, end, bucket):
            return [{"timestamp": gs - 3600, "price": 0.55}, {"timestamp": gs - 120, "price": 0.57}]

    assert grading.grade(conn, Prices())["graded"] == 1
    p = conn.execute("SELECT * FROM paper_picks WHERE token_id = 'sA'").fetchone()
    assert p["clv_pts"] == pytest.approx(100 * (0.57 - 0.5125), abs=1e-3) == p["clv_taker_pts"]
    assert p["pnl"] == pytest.approx(100 * (1 / 0.5125 - 1), abs=0.01)


def test_paper_switches_are_measured_on_every_side(conn):
    """The paper switches (ask 6): the fades' push at full weight and the model with only the 20 best tails are
    measured on every side and kept in the shadow log; each switch, when on, changes what the bet rule bets."""
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start, bet_at = now + timedelta(hours=10), now - timedelta(hours=3)
    game = {"game_start_ts": start, "game_start": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "sport": "nba",
            "event_title": "Spurs vs. Celtics", "last_buy_at": bet_at.isoformat()}
    ml = dict(game, question="Spurs vs. Celtics", condition_id="cS")
    sp = dict(game, question="Spread: Spurs (-1.5)", condition_id="cP", market_type="spreads", line=-1.5)
    _card_positions(conn, [
        # The Spurs: a top-20 tail at its usual stake and a tail ranked 30th at three times it, and a fade.
        dict(ml, outcome="Spurs", token_id="sA", wallet="w1", name="top", role="tail", rating=1.0, stake=100,
             median_stake=100, avg_price=0.50, role_rank=5),
        dict(ml, outcome="Spurs", token_id="sA", wallet="w2", name="deep", role="tail", rating=3.0, stake=300,
             median_stake=100, avg_price=0.50, role_rank=30),
        dict(ml, outcome="Spurs", token_id="sA", wallet="f1", name="fade", role="fade", rating=-2.0, stake=100,
             median_stake=100, avg_price=0.50, role_rank=1),
        # The spread: one top-20 tail at three times its stake.
        dict(sp, outcome="Spurs", token_id="pA", wallet="w3", name="spread", role="tail", rating=3.0, stake=300,
             median_stake=100, avg_price=0.50, role_rank=7)])
    for token, cond in (("sA", "cS"), ("sB", "cS"), ("pA", "cP"), ("pB", "cP")):
        conn.execute("INSERT INTO dash.sides_snap (token_id, condition_id, outcome, price, price_at, bid, ask,"
                     " volume_24h, book_at, fill_price, fill_worst, fill_usd, fill_at)"
                     " VALUES (%s, %s, 'x', 0.50, now(), 0.50, 0.50, 5000, now(), 0.50, 0.50, 100, now())",
                     (token, cond))
    conn.commit()

    def sides():
        return {r["token_id"]: r for r in conn.execute("SELECT * FROM dash.sides_scored").fetchall()}

    s = sides()
    lg = lambda x: 1 / (1 + math.exp(-x))  # noqa
    # Every side is scored, edge or not; the card shows the ones with an edge.
    assert set(s) == {"sA", "sB", "pA", "pB"} and not s["sB"]["has_edge"]
    # The Spurs: both tails count (0.04 + 0.15 in log-odds); the fade counts 0 in the model but holds the side.
    assert s["sA"]["p_model"] == pytest.approx(lg(0.19), abs=1e-4) and s["sA"]["eligible"]
    assert s["sA"]["fades_hold"] and s["sA"]["fade_s"] == pytest.approx(-0.08, abs=1e-4)
    assert not s["sB"]["fades_hold"] and s["sB"]["fades_other_side"] == 1
    # With only the top-20 tails, the Spurs have no edge (0.04 in log-odds is under the fee).
    assert s["sA"]["s_raw_top20"] == pytest.approx(0.04, abs=1e-4)
    assert s["sA"]["edge_top20"] == pytest.approx(100 * (lg(0.04) - 0.5125), abs=0.01) and s["sA"]["edge_top20"] < 0
    assert s["pA"]["eligible"] and s["pA"]["edge_top20"] == s["pA"]["edge_pts"]
    assert {r["token_id"] for r in conn.execute("SELECT token_id FROM dash.best_bets")} == {"sA", "pA"}

    # Each switch, on.
    def eligible_with(key, value):
        conn.execute("UPDATE model_params SET value = %s WHERE key = %s", (value, key))
        conn.commit()
        out = {t for t, r in sides().items() if r["eligible"]}
        conn.execute("UPDATE model_params SET value = 0 WHERE key = %s", (key,))
        conn.commit()
        return out

    assert eligible_with("skip_spreads", 1) == {"sA"}
    assert eligible_with("fade_veto", 1) == {"pA"}
    assert eligible_with("max_tail_rank", 20) == {"pA"}
    assert {t for t, r in sides().items() if r["eligible"]} == {"sA", "pA"}

    # The shadow log keeps the measures; graded, dash.switches compares the rules on the same sides.
    assert grading.log_shadow(conn) == 2
    rows = {r["token_id"]: r for r in conn.execute("SELECT * FROM card_shadow").fetchall()}
    assert rows["sA"]["fades_hold"] and rows["sA"]["edge_top20"] < 0 and rows["pA"]["fades_hold"] is False
    conn.execute("UPDATE card_shadow SET game_start = date_trunc('second', now()) - interval '3 hours'")
    conn.execute("UPDATE card_shadow SET run_at = game_start - interval '2 hours'")
    conn.execute("""INSERT INTO markets (condition_id, question, game_start, closed, payouts) VALUES
                    ('cS', 'Spurs vs. Celtics', now() - interval '3 hours', true, '{1,0}'),
                    ('cP', 'Spread: Spurs (-1.5)', now() - interval '3 hours', true, '{0,1}')""")
    conn.execute("INSERT INTO tokens (token_id, condition_id, outcome_index, outcome) VALUES ('sA', 'cS', 0, 'Spurs'),"
                 " ('sB', 'cS', 1, 'Celtics'), ('pA', 'cP', 0, 'Spurs'), ('pB', 'cP', 1, 'Celtics')")
    conn.commit()
    gs = int(conn.execute("SELECT extract(epoch FROM max(game_start))::bigint AS t FROM card_shadow").fetchone()["t"])

    class Prices(FakeClient):
        def gamma_markets(self, ids):
            return []

        def price_history(self, token_id, start, end, bucket):
            pts = {"sA": [(gs - 3000, 0.49), (gs - 60, 0.56)], "pA": [(gs - 3000, 0.52), (gs - 60, 0.53)]}
            return [{"timestamp": t, "price": p} for t, p in pts.get(token_id, []) if start <= t < end]

    assert grading.grade_shadow(conn, Prices())["graded"] == 2
    sw = {r["variant"]: r for r in conn.execute("SELECT * FROM dash.switches").fetchall()}
    # Rows 8 and 9 compare the live rule with holds at half weight on the same sides; with no holds they agree.
    assert {v: r["sides"] for v, r in sw.items()} == {
        "Live rule": 2, "No spreads": 1, "Fade veto": 1, "Top 20 tails": 1, "Live rule: spreads only": 1,
        "Live rule since holds (Dec 15)": 2, "Holds count half (rule before Dec 15)": 2}
    assert sw["No spreads"]["won_pct"] == 100 and sw["Fade veto"]["won_pct"] == 0
    assert sw["No spreads"]["clv_taker"] == pytest.approx(100 * (0.56 - 0.5125), abs=0.01)
    assert sw["No spreads"]["bid_fill_pct"] == 100 and sw["Fade veto"]["bid_fill_pct"] == 0  # the spread never came back
    assert sw["Fade veto"]["clv_taker"] == pytest.approx(100 * (0.53 - 0.5125), abs=0.01)
    assert sw["Top 20 tails"]["edge_pts"] == s["pA"]["edge_top20"]


def test_watch_becomes_a_pick_once(conn):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start, bet_at = now + timedelta(hours=10), now - timedelta(hours=3)
    _spurs_game(conn, start, bet_at, tails=1)
    # One tail, and our whole stake fills a cent up: an edge, but under the bet rule's 2-point margin.
    conn.execute("UPDATE dash.sides_snap SET fill_price = 0.51, fill_worst = 0.51 WHERE token_id = 'sA'")
    conn.commit()
    assert grading.log_picks(conn) == {"new": 1, "new_picks": 0, "upgraded": 0}
    first = conn.execute("SELECT * FROM paper_picks").fetchone()
    assert not first["is_pick"] and first["stake"] == 0
    _card_positions(conn, [dict(game_start_ts=start, game_start="x", sport="nba", event_title="Spurs vs. Celtics",
                                question="Spurs vs. Celtics", condition_id="cS", outcome="Spurs", token_id="sA",
                                wallet=f"v{i}", name=f"late{i}", role="tail", rating=3.0, stake=300, median_stake=100,
                                avg_price=0.50, role_rank=20 + i) for i in range(2)])
    conn.commit()
    assert grading.log_picks(conn) == {"new": 0, "new_picks": 1, "upgraded": 1}
    second = conn.execute("SELECT * FROM paper_picks").fetchone()
    assert second["is_pick"] and second["stake"] == 100 and second["logged_at"] >= first["logged_at"]
    assert grading.log_picks(conn) == {"new": 0, "new_picks": 0, "upgraded": 0}



def test_a_bet_logged_with_no_stake_gets_one_later(conn):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start, bet_at = now + timedelta(hours=10), now - timedelta(hours=3)
    _spurs_game(conn, start, bet_at)
    # A daily limit used up by another game's bets: the Spurs meet the rule but are logged with no stake.
    conn.execute("INSERT INTO model_params (key, value, note) VALUES ('max_day_pct', 0.03, 'test')")
    conn.execute("""INSERT INTO paper_picks (token_id, condition_id, game_start, game_key, is_pick, mode, stake, price,
                                             cost, p_model) VALUES ('other', 'cX', now() + interval '1 hour', 'x', true,
                                             'paper', 300, 0.5, 0.5, 0.6)""")
    conn.commit()
    assert grading.log_picks(conn) == {"new": 1, "new_picks": 1, "upgraded": 0}
    first = conn.execute("SELECT * FROM paper_picks WHERE token_id = 'sA'").fetchone()
    assert first["is_pick"] and first["stake"] == 0
    card = conn.execute("SELECT * FROM dash.card WHERE token_id = 'sA'").fetchone()
    assert card["status"] == "bet logged" and card["stake"] == 0
    # The limit is lifted (Dec 15): the card sizes it again and the log gives it its stake, once.
    conn.execute("DELETE FROM model_params WHERE key = 'max_day_pct'")
    conn.commit()
    card = conn.execute("SELECT * FROM dash.card WHERE token_id = 'sA'").fetchone()
    assert card["status"] == "bet" and card["stake"] == 100
    assert grading.log_picks(conn) == {"new": 0, "new_picks": 1, "upgraded": 1}
    second = conn.execute("SELECT * FROM paper_picks WHERE token_id = 'sA'").fetchone()
    assert second["is_pick"] and second["stake"] == 100 and second["logged_at"] >= first["logged_at"]
    assert conn.execute("SELECT status FROM dash.card WHERE token_id = 'sA'").fetchone()["status"] == "bet logged"
    assert grading.log_picks(conn) == {"new": 0, "new_picks": 0, "upgraded": 0}


def test_shadow_log_grading(conn):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start, bet_at = now + timedelta(hours=10), now - timedelta(hours=3)
    _spurs_game(conn, start, bet_at, tails=1)
    # One tail, and our whole stake fills a cent up: an edge under the bet rule's margin, so no bet, but the shadow
    # log takes it. A later run sees the bid at 0.48.
    conn.execute("UPDATE dash.sides_snap SET fill_price = 0.51, fill_worst = 0.51 WHERE token_id = 'sA'")
    conn.commit()
    assert grading.log_shadow(conn) == 1
    conn.execute("UPDATE dash.sides_snap SET bid = 0.48 WHERE token_id = 'sA'")
    conn.commit()
    assert grading.log_shadow(conn) == 1
    rows = conn.execute("SELECT * FROM card_shadow ORDER BY run_at").fetchall()
    assert [r["bid"] for r in rows] == [0.50, 0.48] and not any(r["eligible"] for r in rows)
    assert all(0 < r["edge_pts"] < 2 and r["fill"] == 0.51 for r in rows)

    # The game starts: runs 2 hours and 1 hour before it, the result is in.
    conn.execute("UPDATE card_shadow SET game_start = date_trunc('second', now()) - interval '3 hours'")
    conn.execute("UPDATE card_shadow SET run_at = game_start - CASE WHEN bid = 0.50 THEN interval '2 hours'"
                 " ELSE interval '1 hour' END")
    conn.execute("""INSERT INTO markets (condition_id, question, event_title, sport, market_type, game_start, closed)
                    SELECT 'cS', 'Spurs vs. Celtics', 'Spurs vs. Celtics', 'nba', 'moneyline', max(game_start), false
                    FROM card_shadow""")
    conn.execute("INSERT INTO tokens (token_id, condition_id, outcome_index, outcome) VALUES"
                 " ('sA', 'cS', 0, 'Spurs'), ('sB', 'cS', 1, 'Celtics')")
    conn.commit()
    gs = int(conn.execute("SELECT extract(epoch FROM max(game_start))::bigint AS t FROM card_shadow").fetchone()["t"])
    calls = []

    class Prices(FakeClient):
        def gamma_markets(self, ids):
            return []  # not settled yet

        def price_history(self, token_id, start, end, bucket):
            calls.append((token_id, start, end))
            pts = [(gs - 7300, 0.50), (gs - 5000, 0.49), (gs - 1800, 0.52), (gs - 120, 0.57), (gs + 600, 0.80)]
            return [{"timestamp": t, "price": p} for t, p in pts if token_id == "sA" and start <= t < end]

    # Before the result: the close and the resting bids, but nothing graded. One read covers both runs.
    assert grading.grade_shadow(conn, Prices()) == {"open": 2, "closes": 2, "graded": 0}
    assert calls == [("sA", gs - 7200 - 60, gs + 60)]
    first, second = conn.execute("SELECT * FROM card_shadow ORDER BY run_at").fetchall()
    cost = 0.51 + 0.05 * 0.51 * 0.49
    assert first["close_price"] == 0.57 and first["clv_taker_pts"] == pytest.approx(100 * (0.57 - cost), abs=1e-3)
    # The first run's bid (0.50) was reached when the price dipped to 0.49; the second's (0.48) never was.
    assert first["bid_filled"] and first["clv_bid_pts"] == pytest.approx(7.0, abs=1e-3)
    assert second["bid_filled"] is False and second["clv_bid_pts"] == pytest.approx(9.0, abs=1e-3)
    assert first["graded_at"] is None and first["payout"] is None

    # The result: graded without reading the prices again.
    conn.execute("UPDATE markets SET closed = true, payouts = '{1,0}' WHERE condition_id = 'cS'")
    conn.commit()
    assert grading.grade_shadow(conn, Prices()) == {"open": 2, "closes": 0, "graded": 2}
    assert len(calls) == 1
    assert conn.execute("SELECT count(*) AS n FROM card_shadow WHERE graded_at IS NOT NULL AND payout = 1"
                        ).fetchone()["n"] == 2
    assert grading.grade_shadow(conn, Prices())["open"] == 0
    # By margin: at 0, the first run (the fill check passed at both).
    m = {r["margin"]: r for r in conn.execute("SELECT * FROM dash.shadow_margins").fetchall()}
    assert m[0]["sides"] == 1 and m[0]["bid_fill_pct"] == 100 and m[0]["clv_bid_filled"] == 7.0
    assert m[0]["clv_taker"] == pytest.approx(100 * (0.57 - cost), abs=0.01)
    assert m[0]["roi_taker_pct"] == pytest.approx(100 * (1 / cost - 1), abs=0.1)
    assert m[0]["roi_bid_pct"] == pytest.approx(100.0, abs=0.1) and 2 not in m


def test_shadow_close_mirrors_the_other_side(conn):
    """Nothing traded on our side late: the close and the resting bid come from the other side, mirrored."""
    now = datetime.now(timezone.utc).replace(microsecond=0)
    gs_dt = now - timedelta(hours=3)
    conn.execute("""INSERT INTO card_shadow (run_at, token_id, condition_id, game_start, mid, bid, ask, fill, cost,
                                             p_model, edge_pts, fill_ok)
                    VALUES (%s, 'sA', 'cS', %s, 0.5, 0.49, 0.51, 0.51, 0.5225, 0.53, 0.75, true)""",
                 (gs_dt - timedelta(hours=1), gs_dt))
    conn.execute("INSERT INTO markets (condition_id, question, game_start, closed) VALUES ('cS', 'x', %s, false)",
                 (gs_dt,))
    conn.execute("INSERT INTO tokens (token_id, condition_id, outcome_index, outcome) VALUES"
                 " ('sA', 'cS', 0, 'Spurs'), ('sB', 'cS', 1, 'Celtics')")
    conn.commit()
    gs = int(gs_dt.timestamp())

    class Prices(FakeClient):
        def gamma_markets(self, ids):
            return []

        def price_history(self, token_id, start, end, bucket):
            pts = {"sA": [(gs - 30000, 0.50)], "sB": [(gs - 3000, 0.50), (gs - 1200, 0.48), (gs - 60, 0.45)]}
            return [{"timestamp": t, "price": p} for t, p in pts[token_id] if start <= t < end]

    assert grading.grade_shadow(conn, Prices()) == {"open": 1, "closes": 1, "graded": 0}
    r = conn.execute("SELECT * FROM card_shadow").fetchone()
    assert r["close_price"] == pytest.approx(0.55) and r["bid_filled"] is False  # 0.50, 0.52, 0.55 on our side


def test_card_caps_per_game_and_per_day(conn):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start = now + timedelta(hours=10)
    _spurs_game(conn, start, now - timedelta(hours=3), extra_market=True, caps=None)
    card = {r["token_id"]: r for r in conn.execute("SELECT * FROM dash.card").fetchall()}
    # At 5% a bet and a game (Dec 15), each bet gets its quarter Kelly: both fit in the game's $500.
    for t in ("sA", "tO"):
        assert card[t]["eligible"] and card[t]["stake"] > 100
        assert card[t]["stake"] == pytest.approx(2500 * card[t]["kelly"], abs=0.51)
    assert card["sA"]["stake"] + card["tO"]["stake"] <= 500
    # At 1% (before Dec 15) two bets on one game share its 1%.
    conn.execute("UPDATE model_params SET value = 0.01 WHERE key IN ('max_bet_pct', 'max_game_pct')")
    conn.commit()
    card = {r["token_id"]: r for r in conn.execute("SELECT * FROM dash.card").fetchall()}
    assert card["sA"]["eligible"] and card["tO"]["eligible"]
    assert card["sA"]["stake"] == 50 and card["tO"]["stake"] == 50
    # No daily limit (Dec 15, Hasan): $280 already staked today on another game changes nothing.
    assert conn.execute("SELECT count(*) AS n FROM model_params WHERE key = 'max_day_pct'").fetchone()["n"] == 0
    conn.execute("""INSERT INTO paper_picks (token_id, condition_id, game_start, game_key, is_pick, mode, stake, price,
                                             cost, p_model) VALUES ('other', 'cX', now() + interval '1 hour', 'x', true,
                                             'paper', 280, 0.5, 0.5, 0.6)""")
    conn.commit()
    card = {r["token_id"]: r for r in conn.execute("SELECT * FROM dash.card").fetchall()}
    assert card["sA"]["stake"] == 50 and card["tO"]["stake"] == 50
    # A max_day_pct row brings a cap back: 3% leaves $20 of the day, to the first in line.
    conn.execute("INSERT INTO model_params (key, value, note) VALUES ('max_day_pct', 0.03, 'test')")
    conn.commit()
    card = {r["token_id"]: r for r in conn.execute("SELECT * FROM dash.card").fetchall()}
    assert sorted([card["sA"]["stake"], card["tO"]["stake"]]) == [0, 20]
    # A bet already logged on the game uses up its room.
    conn.execute("UPDATE paper_picks SET game_key = %s, stake = 60 WHERE token_id = 'other'", (card["sA"]["game_key"],))
    conn.commit()
    card = {r["token_id"]: r for r in conn.execute("SELECT * FROM dash.card").fetchall()}
    assert card["sA"]["stake"] + card["tO"]["stake"] == 40


def _graded(conn, rows):
    for i, (clv, p, won, days_ago) in enumerate(rows):
        conn.execute(
            """INSERT INTO paper_picks (token_id, condition_id, logged_at, game_start, game_key, is_pick, mode, stake,
                                        price, cost, mid, p_model, shift, clv_pts, payout, roi, pnl, graded_at,
                                        sigorum_view)
               VALUES (%s, %s, now() - make_interval(days => %s), now() - make_interval(days => %s), %s, true,
                       'paper', 100, 0.5, 0.5, %s, %s, %s, %s, %s, %s, %s, now(), %s)""",
            (f"g{i}", f"c{i}", days_ago + 1, days_ago, f"k{i}", p - 0.03, p, 0.12, clv, won, won / 0.5 - 1,
             100 * (won / 0.5 - 1), "agree" if i % 2 else "disagree"))
    conn.commit()


def test_golive_gate_and_auto_pause(conn):
    rnd = random.Random(7)
    # 199 graded picks, well calibrated (50% chances, half won), CLV clearly positive: still paper.
    rows = [(2 + rnd.uniform(-1, 1), 0.5, i % 2, 300 - i) for i in range(199)]
    _graded(conn, rows)
    g = conn.execute("SELECT * FROM dash.golive").fetchone()
    assert g["mode"] == "paper" and g["graded"] == 199 and g["clv_ok"] and g["cal_ok"]
    # The 200th: live.
    _graded_one = [(2.0, 0.5, 1, 100)]
    conn.execute("DELETE FROM paper_picks")
    _graded(conn, rows + _graded_one)
    g = conn.execute("SELECT * FROM dash.golive").fetchone()
    assert g["mode"] == "live" and g["reason"].startswith("Live")
    # The latest 100 turn negative while the whole record stays clearly positive: paused.
    conn.execute("DELETE FROM paper_picks")
    _graded(conn, [(5 + rnd.uniform(-1, 1), 0.5, i % 2, 300 - i) for i in range(100)]
            + [(-1 + rnd.uniform(-1, 1), 0.5, i % 2, 100 - i) for i in range(100)])
    g = conn.execute("SELECT * FROM dash.golive").fetchone()
    assert g["clv_ok"] and g["recent_clv"] < 0 and g["mode"] == "paused"
    # A paused card stakes nothing.
    now = datetime.now(timezone.utc).replace(microsecond=0)
    _spurs_game(conn, now + timedelta(hours=10), now - timedelta(hours=3))
    assert conn.execute("SELECT stake FROM dash.card WHERE token_id = 'sA'").fetchone()["stake"] == 0
    # Poor calibration (everything at 50% wins) keeps it on paper.
    conn.execute("DELETE FROM paper_picks")
    _graded(conn, [(2 + rnd.uniform(-1, 1), 0.5, 1, 300 - i) for i in range(200)])
    g = conn.execute("SELECT * FROM dash.golive").fetchone()
    assert g["clv_ok"] and not g["cal_ok"] and g["mode"] == "paper" and "calibration off" in g["reason"]


def test_review_every_hundred_graded_picks(conn):
    rnd = random.Random(3)
    rows = []
    for i in range(230):
        p = rnd.uniform(0.3, 0.7)
        rows.append((rnd.gauss(1, 3), p, 1 if rnd.random() < p else 0, 300 - i))
    _graded(conn, rows)
    assert grading.review(conn) == 2
    assert grading.review(conn) == 0
    r = conn.execute("SELECT * FROM pick_reviews ORDER BY block").fetchall()
    assert [x["block"] for x in r] == [1, 2] and all(x["n"] == 100 for x in r)
    m = r[1]["metrics"]
    assert m["block"]["n"] == 100 and m["before"]["n"] == 100
    assert set(m["splits"]["sigorum_view"]) == {"agree", "disagree", "none"}
    assert m["push_scale"]["current"] == 1 and m["push_scale"]["block_fit"]["n"] == 100
    assert "Push scale" in r[1]["decision"]
    assert [x["block"] for x in conn.execute("SELECT * FROM dash.reviews").fetchall()] == [2, 1]


def test_fit_scale_finds_the_push_that_fits():
    rnd = random.Random(11)
    rows = []
    for _ in range(3000):
        mid, shift = rnd.uniform(0.3, 0.7), rnd.uniform(0, 0.35)
        p = 1 / (1 + math.exp(-(math.log(mid / (1 - mid)) + 0.5 * shift)))
        rows.append({"mid": mid, "shift": shift, "payout": 1.0 if rnd.random() < p else 0.0})
    fit = grading.fit_scale(rows)
    assert fit["low"] <= 0.5 <= fit["high"] and fit["k"] < 1.5
    assert grading.fit_scale(rows[:10]) is None
    json.dumps(fit)
