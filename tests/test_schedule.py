"""The bet scans' times, the wallet runs between them, and that nothing but a scan places a bet (Hasan, Dec 25 to 30)."""
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from sbmodel import __main__ as cli
from sbmodel import db, schedule
from sbmodel.schedule import TORONTO, next_scan, wallets_due


def at(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=TORONTO)


def test_the_seven_scans_and_the_next_one():
    times, t = [], at(26, 0)
    while (t := next_scan(t)) < at(27, 0):
        times.append(f"{t:%H:%M}")
    assert times == ["02:41", "06:41", "09:50", "12:50", "14:50", "18:50", "22:41"]
    assert next_scan(at(26, 22, 41)) == at(27, 2, 41)
    assert next_scan(at(26, 18, 49).astimezone(schedule.ZoneInfo("UTC"))) == at(26, 18, 50)


@pytest.mark.parametrize("now, last, nightly, due", [
    (at(26, 10, 56), at(26, 7, 56), at(26, 7, 56), "wallets"),   # three hours on
    (at(26, 9, 56), at(26, 7, 56), at(26, 7, 56), None),         # two hours on
    (at(26, 12, 20), at(26, 9, 0), at(26, 6, 47), None),         # late enough, but it would hold up the 12:50 scan
    (at(26, 7, 56), at(26, 3, 0), at(25, 8, 56), "nightly"),     # the day's first from 5 AM on
    (at(26, 6, 47), at(26, 3, 0), at(25, 8, 56), "nightly"),
    (at(26, 6, 15), at(26, 3, 0), at(25, 8, 56), None),          # the 6:41 scan comes first
    (at(26, 9, 20), at(26, 3, 0), at(25, 8, 56), None),          # and here the 9:50 one
    (at(26, 22, 41), at(26, 19, 46), at(26, 6, 47), None),       # the 10:41 scan is only now joining the line (Dec 31)
    (at(26, 22, 43), at(26, 19, 46), at(26, 6, 47), None),
    (at(26, 22, 45), at(26, 19, 46), at(26, 6, 47), "wallets"),  # the ask that comes with the scan waits for it to end
    (at(26, 1, 50), at(25, 21, 56), at(25, 6, 47), "wallets"),   # between the night's scans
    (at(26, 2, 10), at(25, 21, 56), at(25, 6, 47), None),
    (at(26, 4, 30), at(26, 1, 0), at(25, 5, 30), "wallets"),     # before 5 AM it is still yesterday's day
    (at(26, 4, 30), at(26, 1, 0), at(24, 8, 56), "nightly"),     # yesterday had none
    (at(26, 1, 0), None, None, "nightly"),
])
def test_when_a_wallet_run_is_due(now, last, nightly, due):
    assert wallets_due(last, nightly, now) == due


def test_a_day_of_asking_after_every_scan():
    """One every three or four hours but for the afternoon, when the 2:50 PM scan comes too soon after the last: there
    GitHub's timer asks (it did so on each of Dec 26 to 29)."""
    last, nightly, scan, starts = at(25, 21, 56), at(25, 6, 47), at(26, 0), []
    while (scan := next_scan(scan)) < at(27, 0):
        now = scan + timedelta(minutes=6)       # it waits for the scan it was asked for with
        if due := wallets_due(last, nightly, now):
            last, nightly = now, now if due == "nightly" else nightly
            starts.append(f"{now:%H:%M} {due}")
    assert starts == ["02:47 wallets", "06:47 nightly", "09:56 wallets", "12:56 wallets", "18:56 wallets", "22:47 wallets"]
    assert wallets_due(at(26, 12, 56), at(26, 6, 47), at(26, 15, 43)) == "wallets"      # the timer's ask between them


def test_only_a_bet_scan_places_bets(conn, monkeypatch):
    """A wallet run regrades and checks the open buys, and asks refresh to log nothing; a scan does the opposite."""
    from sbmodel import dashboard, discord, grading, prune, rules
    calls = []

    def note(name, value=0):
        return lambda *a, **k: calls.append((name, k)) or value

    monkeypatch.setattr(cli.db, "connect", lambda: conn)
    for module, names in ((cli.discover, ("from_lists", "from_leaderboards", "from_big_games")),
                          (cli.sync, ("sync_all",)), (cli.catalogue, ("refresh_unsettled", "refresh_started")),
                          (cli.picks, ("settle_picks", "fetch_prices")), (cli.scoring, ("score_all",)),
                          (dashboard, ("refresh",)), (discord, ("send_new_bets",)), (prune, ("vacuum",)),
                          (grading, ("snapshot", "grade", "grade_shadow", "check_open_fills")),
                          (rules, ("check_open", "grade"))):
        for name in names:
            monkeypatch.setattr(module, name, note(f"{module.__name__.split('.')[-1]}.{name}"))

    now = datetime.now(TORONTO)
    monkeypatch.setattr(cli.schedule, "next_scan", lambda t: now + timedelta(hours=1))
    db.record_run(conn, "nightly", (now - timedelta(minutes=170)).timestamp())
    monkeypatch.setattr(cli.schedule, "wallets_due", lambda last, nightly, t: "wallets" if last < now - timedelta(minutes=160)
                        else None)
    cli.main(["wallets", "--if-stale"])
    done = dict(calls)
    assert done["dashboard.refresh"]["log_signals"] is False
    assert {"discover.from_big_games", "sync.sync_all", "picks.fetch_prices", "scoring.score_all", "rules.check_open",
            "discord.send_new_bets", "grading.grade", "rules.grade", "prune.vacuum"} <= set(done)
    # It stops reading in time for the scan an hour from now.
    assert done["sync.sync_all"]["deadline"] == pytest.approx((now + timedelta(minutes=40)).timestamp(), abs=5)
    assert done["picks.fetch_prices"]["deadline"] == pytest.approx((now + timedelta(minutes=50)).timestamp(), abs=5)

    calls.clear()
    cli.main(["wallets", "--if-stale"])                      # one has just run
    assert calls == []
    cli.main(["wallets"])                                    # by hand it runs anyway, and still makes way for the scan
    assert dict(calls)["sync.sync_all"]["deadline"] == pytest.approx((now + timedelta(minutes=40)).timestamp(), abs=5)
    calls.clear()

    cli.main(["pregame"])
    done = dict(calls)
    assert done["dashboard.refresh"]["log_signals"] is True
    order = [name for name, _ in calls]                      # games that have begun leave the card before it is made
    assert order.index("sync.sync_all") < order.index("catalogue.refresh_started") < order.index("dashboard.refresh")
    assert "rules.check_open" not in done                    # refresh's rules.run does it
    assert not {"discover.from_big_games", "scoring.score_all"} & set(done)


def test_a_scan_decides_and_sends_its_bets_before_it_reads_the_cards_prices(conn, monkeypatch):
    from sbmodel import dashboard, discord, grading, notify, rules
    order = []

    def note(name):
        return lambda *a, **k: order.append(name) or {}

    for module, name in ((rules, "run"), (discord, "send_new_bets"), (dashboard, "current_prices"), (dashboard, "books"),
                         (dashboard, "fill_check"), (grading, "log_picks"), (grading, "log_shadow"),
                         (notify, "push_new_bets")):
        monkeypatch.setattr(module, name, note(name))
    out = dashboard.refresh(conn, client=object(), log_signals=True)
    assert order[:3] == ["run", "send_new_bets", "current_prices"] and {"rules", "discord", "paper_log"} <= set(out)
    order.clear()
    dashboard.refresh(conn, client=object())        # a wallet run
    assert order[0] == "current_prices" and "run" not in order


def test_githubs_timer_only_ever_asks_for_a_wallet_run():
    text = (Path(__file__).parents[1] / ".github/workflows/nightly.yml").read_text()
    assert "CMD: ${{ github.event.inputs.command || 'wallets' }}" in text
    assert "(github.event_name == 'schedule' && '--if-stale')" in text
    assert "queue: max" in text                              # a waiting scan is never dropped for a later run
