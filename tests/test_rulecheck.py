"""The backtest of Hasan's rules on the paper log (sbmodel/rulecheck.py)."""
import json

from psycopg.types.json import Jsonb

from sbmodel import rulecheck as RC


def test_summary_drawdown_and_welch():
    gs = [f"2026-12-1{i}" for i in range(5)]
    # P&L in game order: +100, -100, -50, +200, -20: the high of 100 falls to -50, a drawdown of 150.
    bets = [(100, 0.02, 1.0, gs[0], "a"), (100, -0.01, -1.0, gs[1], "b"), (50, 0.0, -1.0, gs[2], "c"),
            (100, 0.03, 2.0, gs[3], "d"), (20, 0.01, -1.0, gs[4], "e")]
    s = RC.summary(bets, unfilled=2)
    assert s["bets"] == 5 and s["never_filled"] == 2 and s["avg_stake"] == 74.0
    assert s["pnl"] == 130.0 and s["max_drawdown"] == 150.0 and s["roi_pct"] == round(100 * 130 / 370, 2)
    assert s["avg_clv_pct"] == 1.0
    assert RC.welch([0.03, 0.05, 0.04], [0.0, 0.01, -0.01]) > 3
    assert RC.welch([0.03], [0.0, 0.01]) is None


def _setup(conn):
    """A sharp tail with 60 settled NBA spread bets ten days ago (at 50c; 40 closed at 52c, 20 at 48c) and a newbie
    with 3; the paper log has 15 sides from the last few days, each backed by one of them, priced at a 49c bid."""
    conn.execute("INSERT INTO sources (wallet, name) VALUES ('w1', 'sharp'), ('w2', 'newbie')")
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

    def side(i, wallet, name, *, days_ago, close=None, shadow=True, pick=False, payout=1.0, filled=True):
        tok, cid = f"s{i}A", f"s{i}"
        logged = f"now() - interval '{days_ago * 24:.0f} hours'"
        start = f"now() - interval '{days_ago * 24 - 6:.0f} hours'"
        drivers = [{"name": name, "wallet": wallet, "role": "tail", "side": "for", "stake": 150, "avg_price": 0.50}]
        conn.execute(f"""INSERT INTO paper_picks (token_id, condition_id, logged_at, game_start, sport, event_title,
                             market_type, game_key, is_pick, mode, stake, price, cost, mid, p_model, drivers, entry,
                             bid, filled, close_price, payout)
                         VALUES (%s, %s, {logged}, {start}, 'nba', %s, 'spreads', %s, %s, 'paper', %s, %s, %s, 0.5,
                                 0.55, %s, %s, %s, %s, %s, %s)""",
                     (tok, cid, f"Game {i}", f"Game {i}|x", pick, 100 if pick else 0, 0.49 if pick else 0.51,
                      0.49 if pick else 0.52, Jsonb(drivers), "bid" if pick else "ask", 0.49 if pick else None,
                      filled if pick else None, close, payout if close is not None else None))
        if shadow:
            conn.execute(f"""INSERT INTO card_shadow (run_at, token_id, condition_id, game_start, mid, bid, cost,
                                                      p_model, edge_pts, bid_filled, close_price)
                             VALUES ({logged} + interval '1 minute', %s, %s, {start}, 0.5, 0.49, 0.52, 0.55, 3,
                                     %s, %s)""", (tok, cid, filled, close))

    # The oldest: logged before the sharp's record began, so it had none then.
    side(0, "w1", "sharp", days_ago=12, close=0.53)
    for i in range(1, 13):
        if i % 2:
            side(i, "w1", "sharp", days_ago=4 - i * 0.25, close=0.52 + 0.001 * i, pick=(i == 11),
                 filled=(i != 9))
        else:
            side(i, "w2", "newbie", days_ago=4 - i * 0.25, close=0.47 + 0.001 * i, payout=0.0)
    side(13, "w1", "sharp", days_ago=1, close=0.52, shadow=False)       # no bid on record
    side(14, "w1", "sharp", days_ago=0.5, close=None)                    # not graded yet
    conn.commit()


def test_backtest_decides_each_side_as_of_when_it_was_logged(conn, capsys, monkeypatch):
    _setup(conn)
    r = RC.backtest(conn)
    assert r["logged"] == 15 and r["used"] == 13
    assert r["left_out"] == {"no bid on record": 1, "not graded yet": 1}
    # The sharp's six sides pass every check (edge 2.8%, confidence 59, full Kelly $267); the newbie's are short of
    # bets, and the oldest side came before the sharp had a record.
    assert r["tuned_counts"] == {"bet": 6, "filled": 5, "skips_by_check": {"record": 6, "numbers": 1}}
    assert r["cutoffs"]["tuned_from_train"] is False          # too few bets to tune: Hasan's cutoffs stand
    assert r["split"]["train"]["sides"] == 9 and r["split"]["test"]["sides"] == 4
    test = r["test"]                                           # sides 9 to 12
    assert test["new"]["bets"] == 1 and test["new"]["avg_stake"] == 267.0
    assert test["new"]["never_filled"] == 1                   # side 9's resting buy never filled
    assert test["new"]["avg_clv_pct"] == round(100 * (0.531 / 0.49 - 1), 2)
    # The old card's resting bet (side 11) filled at 49c: 100 x (1 / 0.49 - 1).
    assert test["old"]["bets"] == 1 and test["old"]["pnl"] == round(100 * (1 / 0.49 - 1), 2)
    assert test["skips"]["bets"] == 2 and test["skips"]["roi_pct"] == -100.0
    assert r["train"]["new"]["bets"] == 4 and r["train"]["new"]["never_filled"] == 0
    assert r["verdict"] == "INCONCLUSIVE" and "fewer than 50" in r["why"]

    # With a lower bar the cutoffs are tuned on the oldest sides, and Hasan's rule decides.
    monkeypatch.setattr(RC, "MIN_TRAIN_BETS", 2)
    monkeypatch.setattr(RC, "MIN_TEST_BETS", 1)
    r = RC.backtest(conn)
    assert r["cutoffs"]["tuned_from_train"] is True
    assert r["verdict"] == "APPROVE"
    RC.print_backtest(r)
    out = capsys.readouterr().out
    assert json.loads(out.splitlines()[0][len("RULECHECK "):])["verdict"] == "APPROVE"
    assert "new rules' skips ($100 flat)" in out and "verdict: APPROVE" in out

