"""Wallets sent by hand for review (sbmodel/review.py), against the local test Postgres and a fake Polymarket."""
import json
from datetime import date, timedelta
from types import SimpleNamespace

from test_pipeline import T1, T2, FakeClient, fill

from sbmodel import cleanup, config, picks, review, scoring, sync

AL = "0x" + "a1" * 20
BL = "0x" + "b2" * 20
ACT = {
    AL: [fill(AL, "0xm1", "t1a", "BUY", 0.50, 100, T1 - 7200, "rx1"),
         fill(AL, "0xm2", "t2a", "BUY", 0.40, 250, T2 - 5000, "rx2")],
    BL: [fill(BL, "0xm1", "t1b", "BUY", 0.47, 200, T1 - 100, "rx3")],
}


class ReviewClient(FakeClient):
    """The fake Data API and Gamma, plus the leaderboard lookup, the profile search and the profile page."""

    def __init__(self, boards=None, profiles=None, page=None):
        self.boards = boards or {}
        self.profiles = profiles or []
        self.page = page
        self.asked = []
        self.http = SimpleNamespace(get=lambda url, **kw: SimpleNamespace(
            url=url, status_code=200 if self.page else 404, text=self.page or "not found"))

    def activity(self, wallet, start, max_rows):
        return iter([r for r in ACT.get(wallet, []) if r["timestamp"] >= start][:max_rows])

    def activity_in(self, wallet, ids, start):
        return iter([r for r in ACT.get(wallet, []) if r["condition_id"] in ids and r["timestamp"] >= start])

    def positions(self, wallet, ids, status):
        return []

    def data(self, path, **params):
        assert path == "/v2/leaderboard" and params["category"] == "sports" and params["time_period"] == "all"
        self.asked.append(params["user"])
        return self.boards.get(params["user"]) or {}

    def gamma(self, path, params):
        assert path == "/public-search" and params["search_profiles"] == "true"
        return {"profiles": [p for p in self.profiles if params["q"].lower() in p["name"].lower()]}


def test_parse_inputs():
    wallet = "0x" + "Ab" * 20
    got = review.parse_inputs([
        f"{wallet}, https://polymarket.com/profile/{wallet.lower()}?tab=activity",
        "https://polymarket.com/@NinjaSquirtle\nhttps://polymarket.com/profile/%40dip.",
        "@QueenJane polymarket.com/event/nba-lal-bos-2026-12-15 <https://polymarket.com/@QueenJane>",
    ])
    assert [(k, v) for k, v, _ in got] == [
        ("wallet", wallet.lower()), ("name", "NinjaSquirtle"), ("name", "dip."), ("name", "QueenJane"),
        ("bad", "polymarket.com/event/nba-lal-bos-2026-12-15")]
    assert got[0][2] == wallet  # as it was sent


def test_review_tracks_reads_and_scores_a_hand_sent_wallet(conn, monkeypatch, capsys):
    monkeypatch.setattr(config, "MIN_SETTLED", 1)
    client = ReviewClient(boards={AL: {"user_id": AL, "user_name": "alpha", "x_username": "alphabets",
                                       "pnl": 52000.5, "volume": 900000, "rank_pnl": 321}},
                          profiles=[{"name": "alpha", "pseudonym": "Sharp-Fox", "proxyWallet": AL}])
    # B is tracked already and was scored on an earlier day; an earlier cleanup removed A.
    conn.execute("INSERT INTO sources (wallet, discovered_via) VALUES (%s, ARRAY['trades:big-games'])", (BL,))
    conn.execute("INSERT INTO removed_wallets (wallet, reason) VALUES (%s, 'low activity: under 10 bets in 90 days')",
                 (AL,))
    conn.commit()
    sync.sync_all(conn, client)
    picks.settle_picks(conn)
    picks.fetch_prices(conn, client)
    day0 = date.today() - timedelta(days=1)
    scoring.score_all(conn, day=day0)
    conn.execute("""INSERT INTO scores (wallet, day, n_picks, n_settled, n_clv, wins, losses, pushes, staked, pnl,
                                        flags, eligible, role)
                    VALUES ('0xold', %s, 1, 1, 1, 0, 0, 0, 0, 0, '{}', false, 'thin')""", (day0 - timedelta(days=5),))
    conn.commit()
    b_score = dict(conn.execute("SELECT * FROM scores WHERE wallet = %s", (BL,)).fetchone())
    b_picks = [dict(r) for r in conn.execute(
        "SELECT p.* FROM picks p JOIN sources s ON s.id = p.wallet_id WHERE s.wallet = %s", (BL,))]

    rows = review.review(conn, client, [
        "https://polymarket.com/@alpha", "0x" + AL[2:].upper(),  # the same wallet twice: one verdict
        "nobody-here", "https://polymarket.com/event/nba-x"])
    assert [r["verdict"] for r in rows] == ["neutral", "not found", "not found"]
    a = rows[0]
    assert a["input"] == "https://polymarket.com/@alpha" and a["wallet"] == AL and a["name"] == "alpha"
    assert a["life_pnl"] == 52000.5 and a["life_rank"] == 321 and a["was_tracked"] is False
    assert a["n_clv"] == 2 and a["settled"] == 2 and a["wins"] == 1 and a["losses"] == 1
    assert a["why"].startswith("no clear edge: CLV +0.00") and "over 2 bets" in a["why"]
    assert a["sports"] in ("nba 1, nhl 1", "nhl 1, nba 1")
    assert "0x" in rows[1]["why"] and "profile link" in rows[2]["why"]

    src = conn.execute("SELECT * FROM sources WHERE wallet = %s", (AL,)).fetchone()
    assert src["discovered_via"] == ["manual"] and float(src["lb_pnl"]) == 52000.5 and src["active"]
    assert src["x_handle"] == "alphabets"
    assert conn.execute("SELECT count(*) AS n FROM removed_wallets").fetchone()["n"] == 0
    # Scored into the latest day, so today's views include it; nothing else was touched.
    assert {(r["wallet"], r["day"]) for r in conn.execute("SELECT wallet, day FROM scores")} == {
        (AL, day0), (BL, day0), ("0xold", day0 - timedelta(days=5))}
    assert dict(conn.execute("SELECT * FROM scores WHERE wallet = %s", (BL,)).fetchone()) == b_score
    assert [dict(r) for r in conn.execute(
        "SELECT p.* FROM picks p JOIN sources s ON s.id = p.wallet_id WHERE s.wallet = %s", (BL,))] == b_picks

    review.print_verdicts(rows)
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 3 and all(ln.startswith("REVIEW {") for ln in lines)
    assert json.loads(lines[0][len("REVIEW "):])["verdict"] == "neutral"

    # Sent again: it's tracked now, read only for what's new, and still one row.
    again = review.review(conn, client, [AL])
    assert len(again) == 1 and again[0]["was_tracked"] is True and again[0]["n_clv"] == 2

    # The cleanup leaves a hand-sent wallet alone, whatever its record, unless it's a bot.
    conn.execute("UPDATE scores SET role = 'thin', n_clv = 3 WHERE day = %s", (day0,))
    conn.commit()
    cleanup.remove_wallets(conn, compact=False)
    assert {r["wallet"] for r in conn.execute("SELECT wallet FROM sources")} == {AL}

    # The nightly keeps its lifetime record current, and doesn't start reading a bot again.
    conn.execute("UPDATE sources SET active = false WHERE wallet = %s", (AL,))
    conn.commit()
    client.boards[AL]["pnl"] = 60000
    assert review.refresh_lifetime(conn, client) == 1
    src = conn.execute("SELECT active, lb_pnl FROM sources WHERE wallet = %s", (AL,)).fetchone()
    assert src["active"] is False and float(src["lb_pnl"]) == 60000
    cleanup.remove_wallets(conn, compact=False)
    assert conn.execute("SELECT reason FROM removed_wallets WHERE wallet = %s", (AL,)).fetchone()["reason"].startswith("bot")

    # A full scoring run still prunes the old days a review leaves alone.
    scoring.score_all(conn)
    assert conn.execute("SELECT count(*) AS n FROM scores WHERE wallet = '0xold'").fetchone()["n"] == 0


def test_review_reads_past_the_usual_database_limit(conn, monkeypatch):
    monkeypatch.setattr(config, "DB_STOP_NEW_MB", 0)
    client = ReviewClient(profiles=[{"name": "beta", "proxyWallet": BL}])
    rows = review.review(conn, client, [AL])
    assert rows[0]["verdict"] == "too few bets" and rows[0]["why"] == (
        "2 bets with a closing line, of the 50 needed (5 if they average $10,000+)")
    assert rows[0]["life_pnl"] is None and rows[0]["life_rank"] is None
    assert {r["day"] for r in conn.execute("SELECT day FROM scores")} == {date.today()}  # no scores yet: today
    monkeypatch.setattr(config, "DB_REVIEW_MAX_MB", 0)
    rows = review.review(conn, client, ["@beta"])
    assert rows[0]["verdict"] == "not read yet" and "500 MB" in rows[0]["why"]


def test_a_short_link_is_followed_to_the_profile(conn):
    client = ReviewClient(profiles=[{"name": "beta", "proxyWallet": BL}])
    landed = {"https://t.co/abc": "https://polymarket.com/@beta?via=share",
              "https://t.co/addr": f"https://polymarket.com/profile/{AL}",
              "https://t.co/page": "https://t.co/page"}
    bodies = {"https://t.co/page": '<meta http-equiv="refresh" content="0;URL=https://polymarket.com/@beta">'}
    client.http = SimpleNamespace(get=lambda url, **kw: SimpleNamespace(
        url=landed.get(url, url), status_code=200, text=bodies.get(url, "")))
    rows = review.review(conn, client, ["https://t.co/abc", "https://t.co/addr", "https://t.co/page",
                                        "https://t.co/nowhere"])
    assert [(r.get("wallet"), r["verdict"]) for r in rows] == [
        (BL, "too few bets"), (AL, "too few bets"), (None, "not found")]  # the page lands on beta again: one row
    assert "doesn't lead to a Polymarket profile" in rows[2]["why"]


def test_a_name_is_found_on_its_profile_page_when_the_search_misses(conn):
    client = ReviewClient(page='<script>{"props":{"proxyWallet":"%s","name":"gamma"}}</script>' % BL)
    rows = review.review(conn, client, ["https://polymarket.com/@gamma"])
    assert rows[0]["wallet"] == BL and rows[0]["verdict"] == "too few bets"


def test_review_does_not_keep_a_wallet_without_game_bets(conn):
    nobody = "0x" + "c3" * 20                 # no bets on games (say, politics only)
    client = ReviewClient()
    conn.execute("INSERT INTO sources (wallet, discovered_via) VALUES (%s, ARRAY['trades:big-games'])", (BL,))
    conn.commit()
    rows = {r["wallet"]: r for r in review.review(conn, client, [nobody, AL])}
    assert rows[nobody]["verdict"] == "no bets" and rows[nobody]["why"].endswith("; not tracked")
    assert rows[AL]["verdict"] == "too few bets"
    tracked = {r["wallet"] for r in conn.execute("SELECT wallet FROM sources")}
    assert nobody not in tracked and {AL, BL} <= tracked


def test_a_tape_candidate_gets_no_pass_from_the_cleanup(conn, monkeypatch):
    """Research tape candidates (--via tape) are read and scored like a hand-sent wallet, but tagged 'tape', so the
    cleanup drops one that doesn't hold up; a wallet already sent by hand keeps its 'manual' pass."""
    monkeypatch.setattr(config, "MIN_SETTLED", 1)
    client = ReviewClient(boards={AL: {"user_id": AL, "user_name": "alpha", "pnl": 5000, "volume": 90000,
                                       "rank_pnl": 4321}})
    rows = review.review(conn, client, [AL, BL], via="tape")
    assert [r["wallet"] for r in rows] == [AL, BL] and rows[0]["was_tracked"] is False
    tags = {r["wallet"]: r["discovered_via"] for r in conn.execute("SELECT wallet, discovered_via FROM sources")}
    assert tags == {AL: ["tape"], BL: ["tape"]}
    # B is then sent by hand: it keeps both tags, and with them the hand-sent wallet's pass.
    review.review(conn, client, [BL])
    assert conn.execute("SELECT discovered_via FROM sources WHERE wallet = %s", (BL,)).fetchone()[
        "discovered_via"] == ["tape", "manual"]
    # The nightly keeps a tape candidate's lifetime record current too.
    client.boards[AL]["pnl"] = 6000
    assert review.refresh_lifetime(conn, client) == 1
    assert float(conn.execute("SELECT lb_pnl FROM sources WHERE wallet = %s", (AL,)).fetchone()["lb_pnl"]) == 6000
    # Too few bets: the cleanup drops the tape candidate and keeps the hand-sent one.
    conn.execute("UPDATE scores SET role = 'thin', n_clv = 3")
    conn.commit()
    cleanup.remove_wallets(conn, compact=False)
    assert {r["wallet"] for r in conn.execute("SELECT wallet FROM sources")} == {BL}
    assert conn.execute("SELECT reason FROM removed_wallets WHERE wallet = %s", (AL,)).fetchone()[
        "reason"].startswith("low activity")
    try:
        review.add_wallets(conn, [(AL, None)], via="sheet")
    except ValueError:
        pass
    else:
        raise AssertionError("an unknown tag is refused")


def test_a_quiet_wallet_on_hold_stays_until_it_bets(conn, monkeypatch):
    """Quiet tape candidates put on hold (--via hold, Hasan Dec 20) stay tracked while they don't bet, so the nightly
    reads them again as soon as they do: review keeps one with no game bets, and the cleanup's low-activity and
    no-bets rules pass it like a wallet on a profit leaderboard. A bot or hedger still goes."""
    monkeypatch.setattr(config, "MIN_SETTLED", 1)
    nobody = "0x" + "c3" * 20                 # no bets on games lately
    client = ReviewClient()
    rows = {r["wallet"]: r for r in review.review(conn, client, [nobody, AL], via="hold")}
    assert rows[nobody]["verdict"] == "no bets" and not rows[nobody]["why"].endswith("not tracked")
    tags = {r["wallet"]: r["discovered_via"] for r in conn.execute("SELECT wallet, discovered_via FROM sources")}
    assert tags == {nobody: ["hold"], AL: ["hold"]}
    conn.execute("UPDATE scores SET role = 'thin', n_clv = 3")
    conn.commit()
    cleanup.remove_wallets(conn, compact=False)
    assert {r["wallet"] for r in conn.execute("SELECT wallet FROM sources")} == {nobody, AL}
    conn.execute("UPDATE scores SET role = 'excluded'")
    conn.commit()
    cleanup.remove_wallets(conn, compact=False)
    assert {r["wallet"] for r in conn.execute("SELECT wallet FROM sources")} == {nobody}
