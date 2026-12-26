"""When the pipeline runs (Hasan, Dec 25 and 26; Toronto time).

Bet scans (`pregame`) are the only runs that place bets: "create hourly scans 10 minutes before 8 am - 9 pm so 7:50 am 8:50
am etc then remove all other scans", a late-night one he added to them, at 9:50 PM, and since Dec 26 three night ones, at
10:41 PM, 2:41 AM and 6:41 AM: the 18 together did best in the 90-day replay. Claude scheduled tasks start them on the
minute, since GitHub's own timer starts its runs hours late.

Wallet runs (`wallets`), day and night, are "the scans every 3 hours or so finding new wallets and regrading current
wallets/bets". No timer holds their hours: the scheduled tasks ask for one after each scan and GitHub's timer asks at no set
time, and `wallets --if-stale` runs only if wallets_due says so.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TORONTO = ZoneInfo("America/Toronto")
SCANS = [(2, 41), (6, 41), *((hour, 50) for hour in range(7, 22)), (22, 41)]    # hour and minute of each bet scan
WALLETS_EVERY = timedelta(minutes=160)          # between two starts: under 3 hours, so a late start doesn't cost an hour
KEEP_CLEAR = timedelta(minutes=40)              # a wallet run takes about 20 minutes: none starts this close to a scan
STOP_SYNC, STOP_PRICES = timedelta(minutes=20), timedelta(minutes=10)   # a long one stops reading this long before it
NIGHTLY_HOUR = 5                                # the first from 5 AM on is the nightly: every US game has settled


def next_scan(now: datetime) -> datetime:
    """The first bet scan after now."""
    today = now.astimezone(TORONTO).replace(second=0, microsecond=0)
    times = ((today + timedelta(days=day)).replace(hour=hour, minute=minute) for day in (0, 1) for hour, minute in SCANS)
    return next(t for t in times if t > now)


def wallets_due(last: datetime | None, last_nightly: datetime | None, now: datetime) -> str | None:
    """What `wallets --if-stale` runs now, from when the last wallet run and the last nightly started: "nightly" (a wallet
    run and the day's housekeeping) for the first one from 5 AM on, "wallets" for the others, None if none is due."""
    if last is not None and now - last < WALLETS_EVERY:
        return None
    if next_scan(now) - now < KEEP_CLEAR:
        return None
    local = now.astimezone(TORONTO)
    since = local.replace(hour=NIGHTLY_HOUR, minute=0, second=0, microsecond=0)
    if local < since:
        since -= timedelta(days=1)
    return "nightly" if last_nightly is None or last_nightly < since else "wallets"
