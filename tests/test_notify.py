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


def _bet(conn, token, stake, hours=5, outcome="Grizzlies", question="Heat vs. Grizzlies", market="moneyline",
         line=None):
    conn.execute(
        """INSERT INTO paper_picks (token_id, condition_id, game_start, sport, event_title, question, market_type, line,
                                    outcome, game_key, is_pick, mode, stake, price, cost, mid, p_model, edge_pts,
                                    confidence, max_price, backed_by, entry, bid)
           VALUES (%s, %s, now() + make_interval(hours => %s), 'nba', 'Heat vs. Grizzlies', %s, %s, %s, %s, 'k', true,
                   'paper', %s, 0.45, 0.45, 0.455, 0.493, 2.1, 27, 0.461, 'strawberrycreek', 'bid', 0.45)""",
        (token, "c" + token, hours, question, market, line, outcome, stake))
    conn.commit()


def test_each_staked_bet_is_pushed_once(conn):
    _bet(conn, "a", 8)
    _bet(conn, "zero", 0)                      # logged with no stake: no alert
    _bet(conn, "late", 20, hours=-1)           # its game started already
    http = FakeHttp()
    assert notify.push_new_bets(conn, topic="secret-topic", http=http) == {"pushed": 1}
    (url, body), = http.posts
    assert url == notify.NTFY_URL and "secret-topic" not in url and body["topic"] == "secret-topic"
    assert body["title"] == "New bet: Grizzlies to win, $8"
    assert "Limit buy at 45¢ (max 46.1¢), $8 stake, confidence 27/100" in body["message"]
    assert "Model 49.3% vs market 45.5%, edge 2.1 pts" in body["message"]
    assert body["click"] == notify.SHEET_URL
    assert notify.push_new_bets(conn, topic="secret-topic", http=http) == {"pushed": 0}
    assert len(http.posts) == 1
    # A $0 bet that later gets a stake is pushed then.
    conn.execute("UPDATE paper_picks SET stake = 30 WHERE token_id = 'zero'")
    conn.commit()
    assert notify.push_new_bets(conn, topic="secret-topic", http=http) == {"pushed": 1}


def test_a_failed_push_is_tried_again(conn):
    _bet(conn, "a", 8)
    out = notify.push_new_bets(conn, topic="t", http=FakeHttp(fail=True))
    assert out["pushed"] == 0 and out["unsent"] == 1 and "500" in out["error"]
    assert conn.execute("SELECT count(*) AS n FROM bet_pushes").fetchone()["n"] == 0
    assert notify.push_new_bets(conn, topic="t", http=FakeHttp()) == {"pushed": 1}


def test_no_topic_sends_nothing(conn):
    _bet(conn, "a", 8)
    http = FakeHttp()
    assert notify.push_new_bets(conn, topic="", http=http)["pushed"] == 0
    assert http.posts == [] and conn.execute("SELECT count(*) AS n FROM bet_pushes").fetchone()["n"] == 0


def test_many_new_bets_go_as_one_list(conn):
    for i in range(notify.MAX_SINGLE + 1):
        _bet(conn, f"s{i}", 10, outcome="Rockets", question="Spread: Rockets (-4.5)", market="spreads", line=-4.5)
    http = FakeHttp()
    assert notify.push_new_bets(conn, topic="t", http=http) == {"pushed": notify.MAX_SINGLE + 1}
    (_, body), = http.posts
    assert body["title"] == f"{notify.MAX_SINGLE + 1} new bets"
    assert body["message"].splitlines()[0].startswith("Rockets -4.5 (NBA, Heat vs. Grizzlies, ")


def test_the_bets_sheet_rows(conn):
    _bet(conn, "a", 8)
    _bet(conn, "b", 0, hours=-30)
    conn.execute("""UPDATE paper_picks SET graded_at = now(), filled = false, payout = 1, pnl = 0, close_price = 0.47
                    WHERE token_id = 'b'""")
    conn.commit()
    rows = {r["token_id"]: r for r in conn.execute("SELECT * FROM dash.bets")}
    assert rows["a"]["status"] == "Open" and rows["a"]["order_type"] == "Limit" and rows["a"]["is_new"]
    assert rows["b"]["status"] == "Not filled" and rows["b"]["side_result"] == "Won"
    s = conn.execute("SELECT * FROM dash.bets_summary").fetchone()
    assert (s["bets"], s["open_bets"], s["not_filled"], s["settled"], s["open_stake"]) == (2, 1, 1, 0, 8)


def test_open_resting_buys_are_checked_for_fills(conn):
    import time

    from sbmodel import grading
    _bet(conn, "a", 8)   # resting buys at 45c on a game 5 hours away
    _bet(conn, "b", 10)
    conn.execute("UPDATE paper_picks SET logged_at = now() - interval '2 hours'")
    conn.commit()
    now = int(time.time())

    class Prices:
        def __init__(self, lows):
            self.lows = lows

        def price_history(self, token_id, start, end, bucket):
            return [{"timestamp": now - 7000, "price": 0.50}, {"timestamp": now - 3600, "price": self.lows[token_id]},
                    {"timestamp": now - 600, "price": 0.48}]

    out = grading.check_open_fills(conn, Prices({"a": 0.44, "b": 0.47}), now=now)
    assert out == {"open": 2, "filled": 1, "resting": 1, "unread": 0}
    rows = {r["token_id"]: r for r in conn.execute("SELECT token_id, fill, low_c FROM dash.bets")}
    assert (rows["a"]["fill"], rows["a"]["low_c"]) == ("Filled", 44)
    assert (rows["b"]["fill"], rows["b"]["low_c"]) == ("Resting", 47)
    # A later read never undoes a fill or raises the low.
    grading.check_open_fills(conn, Prices({"a": 0.50, "b": 0.49}), now=now)
    rows = {r["token_id"]: r for r in conn.execute("SELECT token_id, fill, low_c FROM dash.bets")}
    assert (rows["a"]["fill"], rows["a"]["low_c"]) == ("Filled", 44)
    assert (rows["b"]["fill"], rows["b"]["low_c"]) == ("Resting", 47)
    # Once the game starts the order is closed and grading decides.
    conn.execute("UPDATE paper_picks SET game_start = now() - interval '1 minute' WHERE token_id = 'b'")
    conn.commit()
    assert conn.execute("SELECT fill FROM dash.bets WHERE token_id = 'b'").fetchone()["fill"] == "Decided at grading"
