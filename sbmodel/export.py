"""Every tracked wallet with its status and record, as CSV on stdout (each line starts with "CSV|", so it can be
cut out of a run log).

Status: tail, light_tail (a lifetime winner down over the 90 days), fade or neutral from the latest scores; building (10 to 49 bets with a closing price, not ranked
yet); quiet (on a profit leaderboard but betting too little to score); waiting (not downloaded yet).
"""
from __future__ import annotations

import csv
import io
from datetime import datetime, timezone

from .cleanup import PROFIT_BOARDS

COLUMNS = ["status", "rank", "name", "wallet", "profile", "sports", "bets_settled_90d", "bets_with_closing_price",
           "wins", "losses", "staked_usd", "pnl_usd", "net_units", "roi_pct", "closing_edge_pts", "closing_edge_se",
           "shrunk_edge", "results_edge", "lifetime_start", "rating", "median_stake_usd", "alltime_sports_profit_usd", "found_via",
           "heavy", "last_bet_utc"]

SQL = """
WITH latest AS (SELECT * FROM scores WHERE day = (SELECT max(day) FROM scores)),
w AS (
    SELECT src.wallet, src.name, src.heavy, src.lb_pnl, src.last_synced_ts, src.last_sync_at,
           src.discovered_via, l.role, l.n_settled, l.n_clv, l.wins, l.losses, l.staked, l.pnl, l.roi, l.units,
           l.lag_clv, l.lag_clv_se, l.shrunk_edge, l.results_edge, l.rating, l.life_edge, l.median_stake, l.by_sport,
           CASE WHEN l.role IN ('tail', 'light_tail', 'fade', 'neutral') THEN l.role
                WHEN l.role = 'thin' AND l.n_clv >= 10 THEN 'building'
                WHEN src.last_sync_at IS NULL OR (src.heavy AND src.last_synced_ts = 0) THEN 'waiting'
                ELSE 'quiet' END AS status
    FROM sources src LEFT JOIN latest l ON l.wallet = src.wallet
    WHERE src.active
)
SELECT status,
       row_number() OVER (PARTITION BY status ORDER BY
           CASE status WHEN 'tail' THEN -rating WHEN 'light_tail' THEN -rating WHEN 'fade' THEN rating
                       WHEN 'neutral' THEN -rating
                       WHEN 'building' THEN -n_clv ELSE -coalesce(lb_pnl, 0) END NULLS LAST, wallet) AS rank,
       coalesce(nullif(name, ''), '') AS name, wallet,
       (SELECT coalesce(string_agg(x.key, ' ' ORDER BY x.n DESC, x.key), '')
          FROM (SELECT key, coalesce((value->>'n')::int, 0) AS n FROM jsonb_each(coalesce(by_sport, '{}'))
                ORDER BY 2 DESC, 1 LIMIT 3) x) AS sports,
       n_settled, n_clv, wins, losses, round(staked) AS staked, round(pnl) AS pnl, round(units, 1) AS units,
       round(100 * roi, 1) AS roi_pct,
       round(lag_clv, 2) AS lag_clv, round(lag_clv_se, 2) AS lag_clv_se, round(shrunk_edge, 2) AS shrunk_edge,
       round(results_edge, 2) AS results_edge, round(life_edge, 2) AS life_edge, round(rating, 2) AS rating,
       round(median_stake) AS median_stake, round(lb_pnl) AS lb_pnl,
       CASE WHEN discovered_via && %(boards)s::text[] THEN 'profit leaderboard' ELSE 'big games' END AS found_via,
       heavy, last_synced_ts
FROM w
ORDER BY CASE status WHEN 'tail' THEN 0 WHEN 'light_tail' THEN 1 WHEN 'fade' THEN 2 WHEN 'neutral' THEN 3
                     WHEN 'building' THEN 4 WHEN 'quiet' THEN 5 ELSE 6 END, rank
"""


def rows(conn) -> list[list]:
    out = []
    for r in conn.execute(SQL, {"boards": PROFIT_BOARDS}):
        last = (datetime.fromtimestamp(r["last_synced_ts"], timezone.utc).strftime("%Y-%m-%d")
                if r["last_synced_ts"] else "")
        out.append([r["status"], r["rank"], r["name"], r["wallet"], f"https://polymarket.com/profile/{r['wallet']}",
                    r["sports"], r["n_settled"], r["n_clv"], r["wins"], r["losses"], r["staked"], r["pnl"],
                    r["units"], r["roi_pct"], r["lag_clv"], r["lag_clv_se"], r["shrunk_edge"], r["results_edge"],
                    r["life_edge"], r["rating"], r["median_stake"], r["lb_pnl"],
                    r["found_via"], "yes" if r["heavy"] else "", last])
    return out


def print_csv(conn) -> int:
    data = rows(conn)
    for row in [COLUMNS] + data:
        buf = io.StringIO()
        csv.writer(buf, lineterminator="").writerow(["" if v is None else v for v in row])
        print("CSV|" + buf.getvalue(), flush=True)
    return len(data)
