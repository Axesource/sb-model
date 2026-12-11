"""Push the source leaderboard to Google Sheets (optional: needs GOOGLE_SERVICE_ACCOUNT_JSON and SHEET_ID)."""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone

from .scoring import leaderboard

log = logging.getLogger(__name__)

HEADER = ["Wallet", "Name", "X", "Role", "Sports", "Bets (CLV)", "Settled", "W", "L", "P", "Staked $", "P&L $",
          "ROI %", "Raw CLV", "Lagged CLV", "± SE", "Shrunk edge", "Median stake $", "Flags", "Profile"]
TEXT_COLUMNS = (1, 2, 4, 18)  # Name, X, Sports, Flags: written as text even when they start with = + - @
NEUTRAL_ROWS = 100  # the strongest neutral wallets shown under the tails and fades


def _sports(by_sport) -> str:
    """The wallet's three busiest sports with their pick counts, e.g. "nba 120, nfl 40, cs2 12"."""
    items = sorted((by_sport or {}).items(), key=lambda kv: -(kv[1].get("n") or 0))[:3]
    return ", ".join(f"{k} {v.get('n')}" for k, v in items)


def rows(conn, limit: int = 500) -> list[list]:
    out = [HEADER]
    for r in leaderboard(conn, limit):
        f = lambda v, d=2: None if v is None else round(float(v), d)  # noqa: E731
        out.append([r["wallet"], r["name"], r["x_handle"], r["role"], _sports(r["by_sport"]), r["n_clv"],
                    r["n_settled"], r["wins"],
                    r["losses"], r["pushes"], f(r["staked"], 0), f(r["pnl"], 0),
                    None if r["roi"] is None else round(100 * float(r["roi"]), 1),
                    f(r["raw_clv"]), f(r["lag_clv"]), f(r["lag_clv_se"]), f(r["shrunk_edge"]),
                    f(r["median_stake"], 0), ", ".join(r["flags"] or []),
                    f"https://polymarket.com/profile/{r['wallet']}"])
    return out


def sheet_values(table: list[list], neutral: int = NEUTRAL_ROWS) -> list[list]:
    """What the Sources tab shows: every tail and fade, then the strongest neutral wallets. Text cells get a
    leading apostrophe so a name like "-ace" stays text, and Profile is a link formula."""
    out = [list(table[0])]
    shown_neutral = 0
    for r in table[1:]:
        if r[3] == "neutral":
            if shown_neutral >= neutral:
                continue
            shown_neutral += 1
        elif r[3] not in ("tail", "light_tail", "fade"):
            continue
        row = ["" if v is None else v for v in r]
        for j in TEXT_COLUMNS:
            if row[j] != "":
                row[j] = "'" + str(row[j])
        row[-1] = f'=HYPERLINK("https://polymarket.com/profile/"&A{len(out) + 1},"profile")'
        out.append(row)
    return out


def push(conn, tab: str = "Sources") -> bool:
    creds = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
    sheet_id = os.environ.get("SHEET_ID") or "1H3QIY20XFMeKH9GYTcq9RzUvwglw3LNz5PAOMSg3eaw"
    if not creds or not sheet_id:
        log.info("Sheets push skipped (GOOGLE_SERVICE_ACCOUNT_JSON / SHEET_ID not set)")
        return False
    import gspread  # only needed when pushing

    gc = gspread.service_account_from_dict(json.loads(creds))
    sh = gc.open_by_key(sheet_id)
    try:
        ws = sh.worksheet(tab)
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(tab, rows=600, cols=len(HEADER))
    data = sheet_values(rows(conn, 2000))
    ws.clear()
    ws.update(values=data, range_name="A1", value_input_option="USER_ENTERED")
    day = conn.execute("SELECT max(day) AS d FROM scores").fetchone()["d"]
    ws.update_note("A1", f"Source: sb-model database on Supabase (scores table, {day}: all tails and fades, then the "
                         f"{NEUTRAL_ROWS} neutral wallets with the highest shrunk edge), {len(data) - 1} rows, run "
                         f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC by the nightly GitHub Actions job. "
                         "Full query on the Data Sources tab.")
    log.info("Sheets: wrote %d rows to %s", len(data) - 1, tab)
    return True
