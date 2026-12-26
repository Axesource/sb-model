"""Hasan's bet rules (sbmodel/rules.py): the checks, full Kelly, the game cap, the log, the alert line and grading."""
import time
from pathlib import Path

import pytest

from sbmodel import rules

PRM = dict(rules.DEFAULTS)


def bettor(**kw):
    b = {"name": "sharp", "wallet": "w1", "sport": "nba", "market_type": "spreads", "avg_price": 0.50,
         "stake": 150, "median_stake": 100}
    b.update(kw)
    return b


def record(n=60, clv=0.04, both=0.0, sold=0.0, past=None):
    return {"record": {("nba", "spreads"): sorted(past if past is not None else [clv] * n)},
            "both_pct": both, "sold_pct": sold}


def test_fair_price_edge_and_full_kelly():
    now = time.time()
    r = rules.check_bettor(bettor(), record(), 0.49, now - 5, False, PRM, now)
    clv = 0.04 * 60 / (60 + 50)
    fair = 0.50 * (1 + clv)
    assert r["check"] is None and r["clv"] == pytest.approx(clv) and r["fair"] == pytest.approx(fair)
    assert r["edge"] == pytest.approx(fair / 0.49 - 1)
    # Full Kelly on the $10,000 bankroll, rounded down: (fair - price) / (1 - price).
    assert r["kelly"] == int(10_000 * (fair - 0.49) / 0.51)
    assert rules.kelly_stake(0.49, 0.44, PRM) == 892      # 10,000 x 0.05 / 0.56 = 892.86
    assert rules.kelly_stake(0.44, 0.44, PRM) == 0
    quarter = dict(PRM, rule_kelly_fraction=0.25)
    assert rules.kelly_stake(0.49, 0.44, quarter) == 223


@pytest.mark.parametrize("kw, st, bid, age, both_here, check", [
    ({"avg_price": None}, record(), 0.49, 5, False, "numbers"),
    ({}, record(), None, 5, False, "numbers"),
    ({}, record(), 0.49, 61, False, "fresh"),
    ({}, record(n=19), 0.49, 5, False, "record"),
    ({}, record(clv=-0.01), 0.49, 5, False, "clv"),
    ({}, record(n=30), 0.49, 5, False, "past_bets"),            # 50 needed for a confidence score
    ({}, record(both=11), 0.49, 5, False, "both_sides"),
    ({}, record(sold=12), 0.49, 5, False, "sells"),
    ({}, record(), 0.49, 5, True, "both_here"),
    ({"stake": 99}, record(), 0.49, 5, False, "size"),
    ({}, record(clv=0.02), 0.50, 5, False, "edge"),             # 1.1% edge
    ({}, record(clv=0.12), 0.48, 5, False, "price"),            # 4% below the entry, though the edge is big
    ({"avg_price": 0.10}, record(clv=0.05), 0.10, 5, False, "minimum"),  # edge 2.7%, full Kelly $30
])
def test_each_check_decides_a_skip(kw, st, bid, age, both_here, check):
    now = time.time()
    r = rules.check_bettor(bettor(**kw), st, bid, now - age, both_here, PRM, now)
    assert r["check"] == check, r
    assert r["fails"]


def test_a_price_drop_is_a_skip_unless_the_injury_report_shows_no_news():
    now = time.time()

    def check(news, clv=0.12, bid=0.45, **kw):  # 10% below the entry
        return rules.check_bettor(bettor(**kw), record(clv=clv), bid, now, False, PRM, now, news)

    none = {"news": False, "what": "no change on either team"}
    r = check(None)
    assert r["check"] == "price" and r["fails"] == "my price is 10.0% below their entry"
    r = check({"news": True, "what": "Jalen Brunson questionable to out (Knicks)"})
    assert r["check"] == "price" and r["fails"] == ("my price is 10.0% below their entry, injury news since they "
                                                    "bought: Jalen Brunson questionable to out (Knicks)")
    r = check({"news": None, "what": "the NBA injury report couldn't be read"})
    assert r["check"] == "price" and r["fails"].endswith("their entry, the NBA injury report couldn't be read")
    # No news: the drop alone doesn't stop it, the stake is at the lower price, and the deciding line says so.
    r = check(none)
    assert r["check"] is None and r["kelly"] == rules.kelly_stake(r["fair"], 0.45, PRM)
    d = rules.decide_side([r], PRM)
    assert d["verdict"] == "BET" and d["decided_by"] == (
        "every check passed (my price is 10.0% below their entry, no injury news on either team since they bought)")
    # Every other check still applies, and a price within the limit needs no note.
    assert check(none, stake=99)["check"] == "size"
    assert check(none, clv=-0.01)["check"] == "clv"
    r = check(none, bid=0.49)
    assert r["check"] is None and r["note"] is None
    assert rules.decide_side([r], PRM)["decided_by"] == "every check passed"


def test_record_counts_only_this_sport_and_bet_type():
    now = time.time()
    st = {"record": {("nba", "totals"): [0.05] * 80, ("nhl", "spreads"): [0.05] * 80}, "both_pct": 0, "sold_pct": 0}
    r = rules.check_bettor(bettor(), st, 0.49, now, False, PRM, now)
    assert r["check"] == "record" and r["bets"] == 0 and r["fair"] == 0.50
    assert "0 settled NBA spread bets" in r["fails"]


def test_confidence_is_the_chance_of_beating_the_close_at_my_price():
    # 40 past bets closed 4% above their entry and 20 closed 4% below; at 49c against a 50c entry the gap is -2%,
    # so the 40 beat it: 100 x (40 + 25) / (60 + 50).
    past = sorted([0.04] * 40 + [-0.04] * 20)
    gap, hits, conf = rules.confidence(past, 0.50, 0.49, PRM)
    assert gap == pytest.approx(-0.02) and hits == 40 and conf == pytest.approx(100 * 65 / 110)
    # At 52c the gap is +4%, which none beat (a tie isn't a hit).
    assert rules.confidence(past, 0.50, 0.52, PRM)[1:] == (0, pytest.approx(100 * 25 / 110))
    # Under 50 past bets there is no score.
    assert rules.confidence(past[:49], 0.50, 0.49, PRM)[2] is None
    assert rules.confidence(past, None, 0.49, PRM) == (None, None, None)


def test_several_tails_on_a_side_are_one_bet_at_the_lowest_fair_price():
    now = time.time()
    strong = rules.check_bettor(bettor(name="strong"), record(n=200, clv=0.05), 0.49, now, False, PRM, now)
    weak = rules.check_bettor(bettor(name="weak", wallet="w2"), record(n=60, clv=0.04), 0.49, now, False, PRM, now)
    small = rules.check_bettor(bettor(name="small", wallet="w3", stake=10), record(n=300, clv=0.09), 0.49, now,
                               False, PRM, now)
    d = rules.decide_side([strong, weak, small], PRM)
    assert d["verdict"] == "BET" and d["pick"]["name"] == "weak" and d["stake"] == weak["kelly"]
    # The side's confidence is the highest score on it, never a sum: here the small bettor's 300 past bets.
    assert d["confidence"] == pytest.approx(100 * 325 / 350) and d["conf_by"]["name"] == "small"
    # Nobody passes: the tail that got furthest decides the skip.
    thin = rules.check_bettor(bettor(name="thin"), record(n=3), 0.49, now, False, PRM, now)
    d = rules.decide_side([thin, small], PRM)
    assert d["verdict"] == "SKIP" and d["pick"]["name"] == "small" and d["check"] == "size"
    # Every other check passes, but most of its past bets closed below this gap: confidence 41 is a SKIP, and the
    # stake would have been the edge's, whatever the score.
    shaky = rules.check_bettor(bettor(name="shaky"), record(past=[-0.05] * 40 + [0.30] * 20), 0.49, now, False,
                               PRM, now)
    assert shaky["check"] is None and shaky["edge"] > 0.02
    d = rules.decide_side([shaky], PRM)
    assert d["verdict"] == "SKIP" and d["check"] == "confidence" and d["decided_by"] == "confidence 41, needs 50"
    # With no score at all (under 50 past bets) the past-bets check decides it.
    d = rules.decide_side([rules.check_bettor(bettor(), record(n=30), 0.49, now, False, PRM, now)], PRM)
    assert d["verdict"] == "SKIP" and d["check"] == "past_bets" and d["confidence"] is None


def test_a_games_bets_share_its_five_units_in_order_of_edge():
    def bet(token, edge, stake, key="g"):
        return {"verdict": "BET", "check": "passed", "decided_by": "every check passed", "token_id": token,
                "game_key": key, "stake": stake, "pick": {"edge": edge}}
    ds = [bet("a", 0.03, 120), bet("b", 0.05, 400), bet("c", 0.02, 150), bet("d", 0.04, 900, key="h")]
    rules.apply_game_cap(ds, {"h": 100.0}, PRM)
    a, b, c, d = ds
    assert b["stake"] == 400 and a["stake"] == 100 and "stake cut from $120 to the 5-unit game cap" in a["decided_by"]
    assert c["verdict"] == "SKIP" and c["check"] == "game_cap" and c["stake"] == 0
    assert d["stake"] == 400  # $100 already on game h from an earlier run
    # What the cap leaves under the minimum is no bet.
    e = [bet("e", 0.03, 120)]
    rules.apply_game_cap(e, {"g": 460.0}, PRM)
    assert e[0]["verdict"] == "SKIP" and "$40" in e[0]["decided_by"]


class Books:
    def __init__(self, bids, prices=None):
        self.bids, self.prices, self.reads = bids, prices or {}, []

    def book(self, token_id):
        self.reads.append(token_id)
        b = self.bids.get(token_id)
        if b is None:
            return {"bids": [], "asks": []}
        return {"bids": [{"price": str(b), "size": "500"}, {"price": str(round(b - 0.01, 3)), "size": "900"}],
                "asks": [{"price": str(round(b + 0.02, 3)), "size": "500"}]}

    def price_history(self, token_id, start, end, bucket):
        return [{"timestamp": t, "price": p} for t, p in self.prices.get(token_id, []) if start <= t < end]


def _setup(conn):
    """A tail with 60 settled NBA spread bets at 50c, 40 of which closed at 52c (CLV +4%) and 20 at 48c (-4%),
    another with only 3, and a hold; tomorrow's game has two spread lines."""
    conn.execute("INSERT INTO sources (wallet, name) VALUES ('w1', 'sharp'), ('w2', 'newbie'), ('w3', 'slump')")
    ids = {r["wallet"]: r["id"] for r in conn.execute("SELECT wallet, id FROM sources")}
    for i in range(60):
        cid = f"p{i}"
        conn.execute("""INSERT INTO markets (condition_id, question, event_title, sport, market_type, game_start,
                                             closed, payouts)
                        VALUES (%s, 'Spread: Nets (-1.5)', 'Nets vs. Jazz', 'nba', 'spreads',
                                now() - interval '10 days', true, '{1,0}')""", (cid,))
        tok = conn.execute("INSERT INTO tokens (token_id, condition_id, outcome_index, outcome) VALUES (%s, %s, 0,"
                           " 'Nets') RETURNING id", (cid + "a", cid)).fetchone()["id"]
        for w in (["w1", "w2"] if i < 3 else ["w1"]):
            conn.execute("""INSERT INTO picks (wallet_id, token, buy_shares, buy_usdc, avg_price, lag_price,
                                               close_price, payout, pnl, settled)
                            VALUES (%s, %s, 200, 100, 0.50, 0.50, %s, 1, 100, true)""",
                         (ids[w], tok, 0.52 if i < 40 else 0.48))
    soon = conn.execute("SELECT now() + interval '10 hours' AS t").fetchone()["t"]
    gs = soon.strftime("%Y-%m-%dT%H:%M:%SZ")
    for cid, q in (("up", "Spread: Nets (-4.5)"), ("up2", "Spread: Nets (-6.5)")):
        conn.execute("""INSERT INTO markets (condition_id, question, event_slug, event_title, sport, market_type, line, game_start)
                        VALUES (%s, %s, 'nba-por-bkn-2026-12-27', 'Trail Blazers vs. Nets', 'nba', 'spreads', -4.5, %s)""",
                     (cid, q, soon))
        conn.execute("INSERT INTO tokens (token_id, condition_id, outcome_index, outcome) VALUES (%s, %s, 0, 'Nets'),"
                     " (%s, %s, 1, 'Trail Blazers')", (cid + "A", cid, cid + "B", cid))
    cols = ["game_start_ts", "game_start", "sport", "event_title", "question", "market_type", "line", "outcome",
            "token_id", "condition_id", "wallet", "name", "role", "rating", "stake", "avg_price", "median_stake",
            "role_rank"]
    rows = [("upA", "up", "Spread: Nets (-4.5)", "Nets", "w1", "sharp", "tail", 150, 0.50),
            ("upA", "up", "Spread: Nets (-4.5)", "Nets", "w2", "newbie", "tail", 500, 0.50),
            ("upB", "up", "Spread: Nets (-4.5)", "Trail Blazers", "w3", "slump", "light_tail", 300, 0.52),
            ("up2A", "up2", "Spread: Nets (-6.5)", "Nets", "w1", "sharp", "tail", 150, 0.50)]
    for tok, cid, q, outcome, w, name, role, stake, price in rows:
        vals = [soon, gs, "nba", "Trail Blazers vs. Nets", q, "spreads", -4.5, outcome, tok, cid, w, name, role, 1.0,
                stake, price, 100, 1]
        conn.execute(f"INSERT INTO dash.positions_snap ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})",
                     vals)
    conn.commit()


def test_a_run_logs_bets_and_skips_and_grades_them(conn):
    _setup(conn)
    # A 3-unit game here, so the second line on it is a skip (the live setting is 5).
    assert rules.settings(conn)["rule_max_game_units"] == 5
    conn.execute("UPDATE model_params SET value = 3 WHERE key = 'rule_max_game_units'")
    books = Books({"upA": 0.49, "up2A": 0.493})
    out = rules.run(conn, books)
    assert out["decided"] == 2 and out["new_bets"] == 1 and out["skips_by_check"] == {"game_cap": 1}, out
    assert sorted(books.reads) == ["up2A", "upA"]  # the hold's side isn't decided
    log = {r["token_id"]: r for r in conn.execute("SELECT * FROM rule_picks")}
    a, b = log["upA"], log["up2A"]
    avg = (40 * 0.04 - 20 * 0.04) / 60
    fair = 0.50 * (1 + avg * 60 / 110)
    assert a["verdict"] == "BET" and a["bettor"] == "sharp" and a["bettor_bets"] == 60
    assert a["bettor_avg_clv"] == pytest.approx(avg, abs=1e-6) and a["fair_price"] == pytest.approx(fair, abs=1e-6)
    assert a["my_price"] == 0.49 and a["best_ask"] == 0.51 and a["edge"] == pytest.approx(fair / 0.49 - 1, abs=1e-6)
    # The 40 bets that closed 4% up beat the -2% gap: confidence 100 x 65 / 110. It doesn't touch the stake.
    assert a["confidence"] == pytest.approx(100 * 65 / 110) and a["conf_hits"] == 40 and a["conf_bets"] == 60
    # Full Kelly: 10,000 x (fair - 0.49) / 0.51 = $267. The other line, at a smaller edge, gets the $33 left of
    # the game's 3 units: under the minimum, so a SKIP.
    assert a["kelly_stake"] == 267 and a["stake"] == 267 and a["decided_by"] == "every check passed"
    assert a["price_age_s"] < 60 and a["against"] == "slump (hold)"
    assert b["verdict"] == "SKIP" and b["check_code"] == "game_cap" and b["stake"] == 0
    assert b["decided_by"] == "game cap: $33 of its 3 units left"
    backers = {x["name"]: x for x in a["backers"]}
    assert backers["newbie"]["check"] == "record" and backers["sharp"]["check"] is None

    # The alert line has every number the rules ask for, and goes out once.
    conn.execute(Path(rules.__file__).with_name("alerts.sql").read_text())
    conn.commit()
    lines = conn.execute("SELECT * FROM claim_rule_alerts()").fetchall()
    assert [r["token_id"] for r in lines] == ["upA"]
    line = lines[0]["line"]
    assert line.startswith("**Nets −4.5** (NBA, Trail Blazers vs. Nets, ")
    assert ("): BET. Bettor's price 50¢, my price 49¢ (resting buy), fair price 50.4¢, edge 2.8%, confidence 59/100,"
            " stake 2.67 units ($267). Decided by: every check passed. Bettor: sharp, 60 NBA spread bets, CLV +1.3%."
            " Against: slump (hold).") in line, line
    assert conn.execute("SELECT count(*) AS n FROM claim_rule_alerts()").fetchone()["n"] == 0

    # Another run leaves the bet alone; the skip stays a skip (the game's 3 units are taken).
    out = rules.run(conn, books, News(False))
    assert out["already_bet"] == 1 and out["new_bets"] == 0 and out["new_skips"] == 0 and out["open"] == {"resting": 1}

    # The game: the price dipped to 48c after the bet (the resting buy filled), closed at 53c, and the Nets covered.
    now = int(time.time())
    gs = now - 3600
    conn.execute("UPDATE rule_picks SET game_start = to_timestamp(%s), decided_at = to_timestamp(%s)",
                 (gs, now - 5 * 3600))
    conn.execute("UPDATE markets SET game_start = to_timestamp(%s), closed = true, payouts = '{1,0}'"
                 " WHERE condition_id IN ('up', 'up2')", (gs,))
    conn.commit()
    books.prices = {"upA": [(now - 4 * 3600, 0.50), (now - 3 * 3600, 0.48), (gs - 300, 0.53)],
                    "up2A": [(now - 4 * 3600, 0.50), (now - 3 * 3600, 0.49), (gs - 300, 0.50)]}
    out = rules.grade(conn, books)
    assert out["graded"] == 2 and out["filled"] == 1, out
    log = {r["token_id"]: r for r in conn.execute("SELECT * FROM rule_picks")}
    a, b = log["upA"], log["up2A"]
    assert a["filled"] and a["close_price"] == 0.53 and a["clv"] == pytest.approx(0.53 / 0.49 - 1, abs=1e-5)
    assert a["roi"] == pytest.approx(1 / 0.49 - 1, abs=1e-5) and a["pnl"] == pytest.approx(267 * (1 / 0.49 - 1), abs=0.01)
    # The SKIP's resting buy would have filled too (it is graded so the skips that would have filled count beside
    # the bets that did), but a SKIP has no P&L.
    assert b["filled"] and b["pnl"] is None and b["clv"] == pytest.approx(0.50 / 0.493 - 1, abs=1e-5)
    rec = {r["verdict"]: r for r in conn.execute("SELECT * FROM dash.rule_record")}
    assert rec["BET"]["filled"] == 1 and rec["BET"]["staked"] == 267 and rec["BET"]["pnl"] == pytest.approx(277.9)
    assert rec["SKIP"]["counted"] == 1 and rec["SKIP"]["clv_pct"] == pytest.approx(1.42)
    assert conn.execute("SELECT count(*) AS n FROM dash.rule_log").fetchone()["n"] == 2
    # The monthly check: both sides scored 59 and beat the close at my price.
    band = conn.execute("SELECT * FROM dash.rule_confidence").fetchall()
    assert [(r["band"], r["alerts"], r["avg_score"], r["beat_close_pct"], r["warn"]) for r in band] == [
        ("55-64", 2, 59.1, 100.0, False)]


class News:
    """What the injury report says, by event."""

    def __init__(self, says):
        self.says, self.asked = says, []

    def news(self, event_title, game_start, since, now, side):
        self.asked.append((event_title, since))
        return {"news": self.says, "what": {False: "no change on either team",
                                            True: "Ja Morant doubtful to out (Trail Blazers)"}.get(self.says, "not read")}


def test_a_run_looks_for_nba_injury_news_when_only_the_price_drop_stops_a_side(conn):
    _setup(conn)
    ids = {r["token_id"]: r["id"] for r in conn.execute("SELECT id, token_id FROM tokens")}
    w1 = conn.execute("SELECT id FROM sources WHERE wallet = 'w1'").fetchone()["id"]
    conn.execute("INSERT INTO picks (wallet_id, token, first_at, last_at, buy_shares, buy_usdc, avg_price)"
                 " VALUES (%s, %s, 1000, 2000, 300, 150, 0.50)", (w1, ids["upA"]))
    conn.commit()
    books = Books({"upA": 0.45, "up2A": 0.493})     # 10% below sharp's entry on one line, 1.4% on the other
    seen = News(True)
    out = rules.run(conn, books, seen)
    assert seen.asked == [("Trail Blazers vs. Nets", 1000)]      # only the dropped line, since the first buy
    assert out["skips_by_check"] == {"price": 1} and out["nba_news"] == {"news": 1} and out["new_bets"] == 1
    r = conn.execute("SELECT * FROM rule_picks WHERE token_id = 'upA'").fetchone()
    assert r["verdict"] == "SKIP" and r["check_code"] == "price" and "Ja Morant doubtful to out" in r["decided_by"]
    # The next run finds nothing changed after all: a bet at the price read after the look-up, on the game's room left.
    books.reads.clear()
    out = rules.run(conn, books, News(False))
    assert out["new_bets"] == 1 and out["nba_news"] == {"no news": 1} and out["open"] == {"resting": 1}, out
    assert books.reads == ["up2A", "upA", "upA"]  # the open buy's, then the dropped line's before and after the look-up
    r = conn.execute("SELECT * FROM rule_picks WHERE token_id = 'upA'").fetchone()
    other = conn.execute("SELECT stake FROM rule_picks WHERE token_id = 'up2A'").fetchone()["stake"]
    assert r["verdict"] == "BET" and r["my_price"] == 0.45 and r["stake"] == 500 - other
    assert r["decided_by"].startswith("every check passed (my price is 10.0% below their entry, no injury news on"
                                      " either team since they bought); stake cut from $")
    assert r["first_skip"].startswith("my price is 10.0% below their entry, injury news")


def test_other_sports_keep_the_price_limit(conn):
    _setup(conn)
    conn.execute("UPDATE markets SET sport = 'nhl'")
    conn.execute("UPDATE dash.positions_snap SET sport = 'nhl'")
    conn.commit()
    seen = News(False)
    out = rules.run(conn, Books({"upA": 0.45, "up2A": 0.44}), seen)
    assert seen.asked == [] and out["skips_by_check"] == {"price": 2} and "nba_news" not in out


def _decision(conn, token, verdict="SKIP", hours=5, check="edge", edge=0.01, condition=None):
    conn.execute(
        """INSERT INTO rule_picks (token_id, condition_id, decided_at, game_start, sport, event_title, question,
                                   market_type, outcome, verdict, check_code, decided_by, my_price, fair_price, edge,
                                   stake)
           VALUES (%s, %s, now() - interval '3 hours', now() + make_interval(hours => %s), 'nba', 'Heat vs. Magic',
                   'Heat vs. Magic', 'moneyline', 'Heat', %s, %s, 'why', 0.5, 0.505, %s, %s)""",
        (token, condition or "c" + token, hours, verdict, check, edge, 100 if verdict == "BET" else 0))
    conn.commit()


def test_an_unfilled_nba_buy_is_cancelled_on_injury_news(conn):
    """Hasan, Dec 23: "yes apply that same rule to buys that haven't filled yet". One that has filled stays."""
    for t in ("news", "touched", "asked", "quiet", "good", "unread"):
        _decision(conn, t, "BET", check="passed")
        conn.execute("UPDATE rule_picks SET event_title = %s, game_key = 'g' WHERE token_id = %s", (t, t))
    _decision(conn, "puck", "BET", check="passed")
    conn.execute("UPDATE rule_picks SET sport = 'nhl', event_title = 'puck' WHERE token_id = 'puck'")
    conn.commit()
    now = int(time.time())
    # Every buy rests at 50c, from 3 hours ago; the price has come down to one, and another is offered at 49c now.
    books = Books({t: 0.51 for t in ("news", "touched", "quiet", "good", "unread", "puck")} | {"asked": 0.47},
                  {t: [(now - 4 * 3600, 0.49), (now - 3600, 0.52)] for t in ("news", "asked", "quiet", "good", "unread")}
                  | {t: [(now - 7200, 0.50), (now - 3600, 0.55)] for t in ("touched", "puck")})

    class Report:
        asked = {}

        def news(self, event_title, game_start, since, at, side):
            assert side == "Heat"
            self.asked[event_title] = now - since
            return {"quiet": {"news": False, "what": "no change on either team"},
                    "good": {"news": False, "what": "Bam Adebayo questionable to available (Heat)", "helps": True},
                    "unread": {"news": None, "what": "Heat haven't filed their NBA injury report yet"},
                    }.get(event_title, {"news": True, "what": "Bam Adebayo questionable to out (Heat)"})

    report = Report()
    assert rules.run(conn, books, report)["open"] == {
        "cancelled": 1, "filled": 3, "resting": 3, "news not read": 1, "news helps": 1}
    assert set(report.asked) == {"news", "touched", "asked", "quiet", "good", "unread"}      # no hockey
    assert report.asked["news"] == pytest.approx(3 * 3600, abs=5)                    # since the buy went in
    log = {r["token_id"]: r for r in conn.execute("SELECT * FROM rule_picks")}
    assert {t: r["filled"] for t, r in log.items()} == {"news": False, "touched": True, "asked": True, "quiet": None,
                                                         "good": None, "unread": None, "puck": True}
    r = log["news"]
    assert r["verdict"] == "BET" and r["check_code"] == "cancelled" and r["pnl"] == 0 and r["graded_at"] is None
    assert r["decided_by"].startswith("why; buy cancelled ") and r["decided_by"].endswith(
        "M, not filled, injury news since it went in: Bam Adebayo questionable to out (Heat)")
    # Only the three still resting are looked at again.
    books.reads.clear()
    assert rules.run(conn, books, report)["open"] == {"resting": 3, "news not read": 1, "news helps": 1}
    assert books.reads == ["quiet", "good", "unread"]

    # The price comes down to the cancelled buy later and the side wins: still no fill and no P&L, but the close and
    # the CLV are kept, to see what cancelling saved. The buy that filled keeps its fill and its P&L.
    gs = now - 1800
    conn.execute("UPDATE rule_picks SET game_start = to_timestamp(%s)", (gs,))
    for t in ("news", "asked"):
        books.prices[t] = [(now - 2 * 3600, 0.52), (gs - 900, 0.45 if t == "news" else 0.52), (gs - 300, 0.51)]
        conn.execute("INSERT INTO markets (condition_id, game_start, closed, payouts) VALUES (%s, to_timestamp(%s), true,"
                     " '{1,0}')", ("c" + t, gs))
        conn.execute("INSERT INTO tokens (token_id, condition_id, outcome_index) VALUES (%s, %s, 0)", (t, "c" + t))
    conn.commit()
    rules.grade(conn, books)
    log = {r["token_id"]: r for r in conn.execute("SELECT * FROM rule_picks")}
    r = log["news"]
    assert r["graded_at"] and r["filled"] is False and r["pnl"] == 0 and r["clv"] == pytest.approx(0.02)
    assert log["asked"]["filled"] is True and log["asked"]["pnl"] == 100
    rec = conn.execute("SELECT * FROM dash.rule_record WHERE verdict = 'BET'").fetchone()
    assert rec["counted"] == 1 and rec["pnl"] == 100
    # Before the close is in, or once the game is moved, a cancelled buy stays cancelled.
    conn.execute("UPDATE rule_picks SET graded_at = NULL WHERE token_id = 'news'")
    conn.execute("UPDATE markets SET game_start = now() + interval '1 day', closed = false WHERE condition_id = 'cnews'")
    conn.commit()
    assert rules.grade(conn, books)["moved"] == 1
    r = conn.execute("SELECT * FROM rule_picks WHERE token_id = 'news'").fetchone()
    assert r["filled"] is False and r["check_code"] == "cancelled" and r["pnl"] == 0 and r["clv"] is None


def test_a_cancelled_buy_frees_its_games_room_and_isnt_bet_again(conn):
    _setup(conn)
    key = rules.game_key("Trail Blazers vs. Nets", conn.execute(
        "SELECT game_start FROM dash.positions_snap LIMIT 1").fetchone()["game_start"])
    _decision(conn, "up2A", "BET", hours=10, check="cancelled")
    conn.execute("UPDATE rule_picks SET game_key = %s, stake = 400, filled = false", (key,))
    conn.commit()
    out = rules.run(conn, Books({"upA": 0.49, "up2A": 0.49}), News(False))
    assert out["already_bet"] == 1 and out["new_bets"] == 1
    stakes = {r["token_id"]: r["stake"] for r in conn.execute("SELECT token_id, stake FROM rule_picks")}
    assert stakes == {"upA": 267, "up2A": 400}       # full Kelly, not the $100 the $400 would have left


def test_a_moved_game_is_read_again_at_its_new_start(conn):
    """A bet whose game Polymarket moves later forgets the close and the fill read at the old start, and is open."""
    _decision(conn, "m", "BET", hours=-1, check="passed")
    conn.execute("UPDATE rule_picks SET filled = false, close_price = 0.52, clv = 0.04")
    conn.execute("INSERT INTO markets (condition_id, game_start) VALUES ('cm', now() + interval '2 days')")
    conn.commit()
    assert rules.grade(conn, None)["moved"] == 1
    r = conn.execute("SELECT * FROM rule_picks").fetchone()
    assert r["filled"] is None and r["close_price"] is None and r["clv"] is None


def test_a_game_that_began_early_is_graded_at_its_real_start(conn):
    """The rules had the game for an hour ago, and check_open marked the buy filled; Polymarket now says it began an hour before
    that. The price came down to the buy only in play, so it never filled, and the close is the last price before the real
    start. A side decided once the game was on is no bet at all."""
    now = int(time.time())
    for token, cond, ago in (("a", "ca", 5), ("b", "ca", 1.5), ("off", "ca", 5)):
        _decision(conn, token, "BET", hours=-1, check="cancelled" if token == "off" else "passed", condition=cond)
        conn.execute("UPDATE rule_picks SET decided_at = now() - %s * interval '1 hour', filled = %s, pnl = %s WHERE token_id = %s",
                     (ago, token != "off", 0 if token == "off" else None, token))
    conn.execute("INSERT INTO markets (condition_id, game_start, closed) VALUES ('ca', to_timestamp(%s), true)", (now - 2 * 3600,))
    conn.commit()
    prices = [(now - 4 * 3600, 0.52), (now - 2 * 3600 - 300, 0.55), (now - 5400, 0.40), (now - 3700, 0.97)]
    out = rules.grade(conn, Books({}, {"a": prices, "b": prices, "off": prices}))
    assert out["in_play"] == 1 and out["missed"] == 2 and out["filled"] == 0
    got = {r["token_id"]: r for r in conn.execute("SELECT * FROM rule_picks")}
    a, b, off = got["a"], got["b"], got["off"]
    assert int(a["game_start"].timestamp()) == now - 2 * 3600 and a["filled"] is False and a["close_price"] == 0.55 and a["pnl"] == 0
    assert b["filled"] is False and b["pnl"] == 0 and b["close_price"] is None and b["graded_at"] is not None
    assert off["filled"] is False and off["pnl"] == 0


def test_a_buy_that_filled_before_an_early_start_counts(conn):
    now = int(time.time())
    _decision(conn, "a", "BET", hours=-1, check="passed", condition="ca")
    conn.execute("UPDATE rule_picks SET decided_at = now() - interval '5 hours', filled = true")
    conn.execute("INSERT INTO markets (condition_id, game_start, closed) VALUES ('ca', to_timestamp(%s), true)", (now - 2 * 3600,))
    conn.commit()
    out = rules.grade(conn, Books({}, {"a": [(now - 3 * 3600, 0.49), (now - 2 * 3600 - 300, 0.55)]}))
    assert out["filled"] == 1 and conn.execute("SELECT filled FROM rule_picks").fetchone()["filled"] is True


def test_a_skip_that_becomes_a_bet_drops_the_close_and_fill_read_for_the_skip(conn):
    """A skip can be graded at the old start of a game that then moves. The bet made later is another buy, at another
    price and time, so what was read for the skip says nothing about it."""
    _setup(conn)
    _decision(conn, "upA", "SKIP", hours=-1, check="price")
    conn.execute("UPDATE rule_picks SET filled = true, close_price = 0.52, clv = 0.04")
    conn.commit()
    rules.run(conn, Books({"upA": 0.49, "up2A": 0.49}), News(False))
    r = conn.execute("SELECT * FROM rule_picks WHERE token_id = 'upA'").fetchone()
    assert r["verdict"] == "BET" and r["filled"] is None and r["close_price"] is None and r["clv"] is None


def test_pruning_keeps_the_markets_the_rules_wait_on(conn):
    """A market nobody holds any more (its wallet was dropped) stays while a bet on it has no result."""
    from sbmodel import prune
    for c in ("wait", "done", "nobody"):
        conn.execute("INSERT INTO markets (condition_id, market_type) VALUES (%s, 'moneyline')", (c,))
    _decision(conn, "w", "BET", hours=-1, check="passed", condition="wait")
    _decision(conn, "d", "BET", hours=-40, check="passed", condition="done")
    conn.execute("UPDATE rule_picks SET graded_at = now() WHERE token_id = 'd'")
    conn.commit()
    prune.prune(conn)
    assert [r["condition_id"] for r in conn.execute("SELECT condition_id FROM markets")] == ["wait"]
