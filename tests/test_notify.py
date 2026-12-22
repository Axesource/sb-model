"""Phone alerts for new bets (sbmodel/notify.py): each staked bet once, a failed send tried again, nothing without
a topic."""
from sbmodel import notify


class FakeHttp:
    def __init__(self, fail=False):
        self.posts, self.fail = [], fail

    def post(self, url, json=None, headers=None, timeout=None):
        self.posts.append((url, json))

        class R:
            status_code = 500 if self.fail else 200
            text = "down" if self.fail else "{}"
        return R()


def _bet(conn, token, stake=267, hours=5, outcome="Grizzlies", question="Heat vs. Grizzlies", market="moneyline",
         line=None, verdict="BET"):
    """A decision of Hasan's rules."""
    conn.execute(
        """INSERT INTO rule_picks (token_id, condition_id, decided_at, game_start, sport, event_title, question,
                                   market_type, line, outcome, verdict, decided_by, bettor, bettor_price, my_price,
                                   fair_price, edge, stake, confidence)
           VALUES (%s, %s, now(), now() + make_interval(hours => %s), 'nba', 'Heat vs. Grizzlies', %s, %s, %s, %s, %s,
                   'every check passed', 'strawberrycreek', 0.46, 0.45, 0.4622, 0.0271, %s, 62.8)""",
        (token, "c" + token, hours, question, market, line, outcome, verdict, stake))
    conn.commit()


def _card_bet(conn, token, stake=30, hours=5, logged="2026-12-22 17:37+00"):
    """A bet of the old card's."""
    conn.execute(
        """INSERT INTO paper_picks (token_id, condition_id, logged_at, game_start, sport, event_title, question,
                                    market_type, outcome, game_key, is_pick, mode, stake, price, cost, mid, p_model,
                                    edge_pts, confidence, max_price, backed_by, entry, bid)
           VALUES (%s, %s, %s, now() + make_interval(hours => %s), 'nba', 'Heat vs. Grizzlies', 'Heat vs. Grizzlies',
                   'moneyline', 'Grizzlies', 'k', true, 'paper', %s, 0.40, 0.40, 0.405, 0.443, 2.1, 27, 0.411,
                   'MadridTime', 'bid', 0.40)""",
        (token, "c" + token, logged, hours, stake))
    conn.commit()


def _since(conn, hours):
    """Reset the results to the games that start after this many hours ago."""
    conn.execute("UPDATE model_params SET value = extract(epoch FROM now()) - 3600 * %s WHERE key = 'paper_start'",
                 (hours,))
    conn.commit()


def test_each_bet_is_pushed_once(conn):
    _bet(conn, "a", 267)
    _bet(conn, "skip", 0, verdict="SKIP")      # no bet: no alert
    _bet(conn, "late", 120, hours=-1)          # its game started already
    http = FakeHttp()
    assert notify.push_new_bets(conn, topic="secret-topic", http=http) == {"pushed": 1}
    (url, body), = http.posts
    assert url == notify.NTFY_URL and "secret-topic" not in url and body["topic"] == "secret-topic"
    assert body["title"] == "New bet: Grizzlies to win, $267"
    assert "Limit buy at 45¢, $267 stake, confidence 63/100" in body["message"]
    assert "Fair price 46.2¢, bettor's price 46¢, edge 2.7%\nBettor: strawberrycreek" in body["message"]
    assert body["click"] == notify.SHEET_URL
    assert notify.push_new_bets(conn, topic="secret-topic", http=http) == {"pushed": 0}
    assert len(http.posts) == 1
    # A side skipped at first is pushed once it passes.
    conn.execute("UPDATE rule_picks SET verdict = 'BET', stake = 113 WHERE token_id = 'skip'")
    conn.commit()
    assert notify.push_new_bets(conn, topic="secret-topic", http=http) == {"pushed": 1}


def test_a_failed_push_is_tried_again(conn):
    _bet(conn, "a")
    out = notify.push_new_bets(conn, topic="t", http=FakeHttp(fail=True))
    assert out["pushed"] == 0 and out["unsent"] == 1 and "500" in out["error"]
    assert conn.execute("SELECT count(*) AS n FROM bet_pushes").fetchone()["n"] == 0
    assert notify.push_new_bets(conn, topic="t", http=FakeHttp()) == {"pushed": 1}


def test_no_topic_sends_nothing(conn):
    _bet(conn, "a")
    http = FakeHttp()
    assert notify.push_new_bets(conn, topic="", http=http)["pushed"] == 0
    assert http.posts == [] and conn.execute("SELECT count(*) AS n FROM bet_pushes").fetchone()["n"] == 0


def test_many_new_bets_go_as_one_list(conn):
    for i in range(notify.MAX_SINGLE + 1):
        _bet(conn, f"s{i}", 60, outcome="Rockets", question="Spread: Rockets (-4.5)", market="spreads", line=-4.5)
    http = FakeHttp()
    assert notify.push_new_bets(conn, topic="t", http=http) == {"pushed": notify.MAX_SINGLE + 1}
    (_, body), = http.posts
    assert body["title"] == f"{notify.MAX_SINGLE + 1} new bets"
    assert body["message"].splitlines()[0].startswith("Rockets −4.5 (NBA, Heat vs. Grizzlies, ")


def test_the_reset_keeps_the_open_bets_and_archives_the_rest(conn):
    """Hasan, Dec 22: his rules' bets are the bets, and the results restart from the open ones."""
    _since(conn, 1)
    _bet(conn, "new")                                             # his rules' bet
    _bet(conn, "both", 267)                                       # and one the card had logged too:
    _card_bet(conn, "both", 30)                                   # counted once, as his rules bet it
    _bet(conn, "skip", 0, verdict="SKIP")
    _card_bet(conn, "carried", 39)                                # the card's bet, open at the reset
    _card_bet(conn, "over", 90, hours=-30)                        # one that was over by then
    _card_bet(conn, "after", 50, logged="2026-12-22 20:30+00")    # the card's log since: only to compare
    conn.execute("""UPDATE paper_picks SET graded_at = now(), filled = true, payout = 1, roi = 1.5, pnl = 135,
                           close_price = 0.42, clv_pts = 2 WHERE token_id = 'over'""")
    conn.commit()
    rows = {r["token_id"]: r for r in conn.execute("SELECT * FROM dash.paper_bets")}
    assert set(rows) == {"new", "both", "carried"}
    new, both, old = rows["new"], rows["both"], rows["carried"]
    assert (new["status"], new["fill"], new["order_type"], new["is_new"]) == ("Open", "Resting", "Limit", True)
    assert (new["price_c"], new["fair_c"], new["edge_pct"], new["confidence"], new["bettor_c"]) == (45, 46.2, 2.71, 63, 46)
    assert (both["rules"], both["stake"], both["price_c"]) == ("new", 267, 45)
    # The card worked out its chance, edge and confidence another way, so its bet shows none.
    assert (old["rules"], old["stake"], old["price_c"], old["bettor"]) == ("old", 39, 40, "MadridTime")
    assert old["fair_c"] is None and old["edge_pct"] is None and old["confidence"] is None
    s = conn.execute("SELECT * FROM dash.paper_results").fetchone()
    assert (s["bets"], s["open_bets"], s["not_started"], s["open_stake"]) == (3, 3, 3, 573)
    assert (s["settled"], s["won"], s["staked"], s["pnl"], s["return_pct"], s["archived"]) == (0, 0, 0, 0, None, 1)
    kept = conn.execute("SELECT * FROM dash.paper_archive").fetchall()
    assert [(r["token_id"], r["status"], r["pnl"], r["clv_pct"]) for r in kept] == [("over", "Won", 135, 5)]
    # 0 brings the earlier results back; nothing was deleted.
    conn.execute("UPDATE model_params SET value = 0 WHERE key = 'paper_start'")
    s = conn.execute("SELECT * FROM dash.paper_results").fetchone()
    assert (s["bets"], s["won"], s["pnl"], s["archived"]) == (4, 1, 135, 0)


def test_the_totals_count_the_bets_that_happened(conn):
    _since(conn, 48)
    for t, stake, filled, payout, roi, pnl, clv in (
            ("won", 200, True, 1, 1.2222, 244.44, 0.02), ("lost", 100, True, 0, -1, -100, -0.01),
            ("void", 100, True, 0.5, 0.1111, 11.11, 0.01), ("missed", 150, False, 1, 1.2222, 0, 0.05)):
        _bet(conn, t, stake, hours=-6)
        conn.execute("""UPDATE rule_picks SET graded_at = now(), filled = %s, payout = %s, roi = %s, pnl = %s, clv = %s,
                               close_price = 0.46 WHERE token_id = %s""", (filled, payout, roi, pnl, clv, t))
    _bet(conn, "playing", 60, hours=-1)
    _bet(conn, "unfilled", 70, hours=-1)      # its game is on, but the order never filled: closed, no bet
    conn.execute("UPDATE rule_picks SET filled = false, close_price = 0.5, clv = 0.11 WHERE token_id = 'unfilled'")
    conn.commit()
    rows = {r["token_id"]: r for r in conn.execute("SELECT * FROM dash.paper_bets")}
    assert {t: r["status"] for t, r in rows.items()} == {
        "won": "Won", "lost": "Lost", "void": "Void", "missed": "Not filled", "playing": "In play",
        "unfilled": "Not filled"}
    assert rows["missed"]["side_result"] == "Won" and rows["missed"]["clv_pct"] is None
    assert rows["missed"]["roi_pct"] is None and rows["unfilled"]["side_result"] is None
    assert rows["playing"]["fill"] == "Decided at grading"
    s = conn.execute("SELECT * FROM dash.paper_results").fetchone()
    assert (s["bets"], s["open_bets"], s["not_started"], s["open_stake"], s["not_filled"]) == (6, 1, 0, 60, 2)
    assert (s["settled"], s["won"], s["lost"], s["void"]) == (3, 1, 1, 1)
    assert (s["staked"], s["pnl"], s["return_pct"], s["avg_clv_pct"]) == (400, 155.55, 38.9, 0.5)


def test_open_resting_buys_are_checked_for_fills(conn):
    import time

    from sbmodel import grading
    _since(conn, 1)
    _bet(conn, "a")             # his rules' resting buy at 45c, on a game 5 hours away
    _card_bet(conn, "b", 39)    # one the old card placed at 40c
    conn.execute("UPDATE rule_picks SET decided_at = now() - interval '2 hours'")
    conn.execute("UPDATE paper_picks SET logged_at = least(logged_at, now() - interval '2 hours')")
    conn.commit()
    now = int(time.time())

    class Prices:
        def __init__(self, lows):
            self.lows = lows

        def price_history(self, token_id, start, end, bucket):
            return [{"timestamp": now - 7000, "price": 0.50}, {"timestamp": now - 3600, "price": self.lows[token_id]},
                    {"timestamp": now - 600, "price": 0.48}]

    out = grading.check_open_fills(conn, Prices({"a": 0.44, "b": 0.42}), now=now)
    assert out == {"open": 2, "filled": 1, "resting": 1, "unread": 0}
    rows = {r["token_id"]: r for r in conn.execute("SELECT token_id, fill, low_c FROM dash.paper_bets")}
    assert (rows["a"]["fill"], rows["a"]["low_c"]) == ("Filled", 44)
    assert (rows["b"]["fill"], rows["b"]["low_c"]) == ("Resting", 42)
    # A later read never undoes a fill or raises the low.
    grading.check_open_fills(conn, Prices({"a": 0.50, "b": 0.44}), now=now)
    rows = {r["token_id"]: r for r in conn.execute("SELECT token_id, fill, low_c FROM dash.paper_bets")}
    assert (rows["a"]["fill"], rows["a"]["low_c"]) == ("Filled", 44)
    assert (rows["b"]["fill"], rows["b"]["low_c"]) == ("Resting", 42)
    # Once the game starts the order is closed and grading decides.
    conn.execute("UPDATE paper_picks SET game_start = now() - interval '1 minute' WHERE token_id = 'b'")
    conn.commit()
    assert conn.execute("SELECT fill FROM dash.paper_bets WHERE token_id = 'b'").fetchone()["fill"] == "Decided at grading"
