"""Push the source leaderboard to Google Sheets (optional: needs GOOGLE_SERVICE_ACCOUNT_JSON and SHEET_ID)."""
from __future__ import annotations

import json
import logging
import os

from .scoring import leaderboard

log = logging.getLogger(__name__)

HEADER = ["Wallet", "Name", "X", "Role", "Sports", "Bets (CLV)", "Settled", "W", "L", "P", "Staked $", "P&L $",
          "ROI %", "Raw CLV", "Lagged CLV", "± SE", "Shrunk edge", "Median stake $", "Flags", "Profile"]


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
    data = rows(conn)
    ws.clear()
    ws.update(values=data, range_name="A1", value_input_option="USER_ENTERED")
    return True
