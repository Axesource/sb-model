"""The tape board: every wallet's pre-game sports record from the sports tape (research/tape.py), with the ones the
tracker doesn't follow marked, so the best of them can be sent to `python -m sbmodel review --wallet ...`.

A pick is a wallet's pre-game buys of one outcome token, held to settlement, close to the tracker's (sbmodel/picks.py
and scoring.py): at least $5 bought before the start; left out when mostly sold again before the start (flipped),
bought at 97c or more, bought 25c or more from the close (off market), or on a market refunded at 50/50.

- close: the volume-weighted price of the condition's fills in the last 15 minutes before the start (outcome 1 read as
  1 - outcome 0), else its last fill before the start.
- lagged price: the condition's last fill at or before 10 minutes after the pick's first buy (what a copier could
  get), as the tracker's lagged CLV.
- raw CLV = close - average buy price; lagged CLV = close - lagged price; both in points.

A wallet's role here follows the tracker's tail test on lagged CLV (above 1.96 standard errors, 50+ picks); the
tracker's flags (bots, hedgers, market makers) aren't replayed, but `maker_share` (the share of its pre-game buying
done by resting orders) and `both_sides` (picks on both sides of one market) show the likely ones. The tracker's own
review decides.

Reads the tape release (or TAPE_DIR with --local); writes OUT/tape_board.csv.gz and results/tape_board.json. With
DATABASE_URL (read-only) it marks the wallets the tracker follows or has removed.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import tempfile
from pathlib import Path

from .common import OUT, emit

WORK = Path(os.environ.get("TAPE_DIR", "tape"))
RES = Path(__file__).parent / "results"
MIN_PICKS = 50
CLOSE_WINDOW = 900
LAG = 600

SQL = """
CREATE OR REPLACE TABLE cat AS SELECT * FROM read_csv_auto('{cat}', header=true, quote='"', escape='"', sample_size=-1);
CREATE OR REPLACE TABLE fills AS SELECT ts, wallet, role, side, tid, usdc, shares FROM read_csv('{fills}', header=true,
  columns={{'ts': 'BIGINT', 'block': 'BIGINT', 'log_index': 'INTEGER', 'ex': 'VARCHAR', 'wallet': 'VARCHAR', 'role': 'VARCHAR',
           'side': 'VARCHAR', 'tid': 'BIGINT', 'usdc': 'DOUBLE', 'shares': 'DOUBLE', 'fee': 'DOUBLE'}}, filename=true)
  WHERE NOT (filename LIKE '%/fills-%' AND block BETWEEN 99469992 AND 99683498);    -- the pfills have every exchange there
CREATE OR REPLACE TABLE f AS
  SELECT f.ts, f.wallet, f.role, f.side, f.usdc, f.shares, c.tid, c.condition_id, c.outcome_index, c.sport, c.gs,
         c.payout, c.closed,
         CASE WHEN c.outcome_index = 0 THEN f.usdc / f.shares ELSE 1 - f.usdc / f.shares END AS p0
  FROM fills f JOIN cat c USING (tid)
  WHERE f.shares > 0 AND f.ts IS NOT NULL AND c.gs IS NOT NULL;
CREATE OR REPLACE TABLE closes AS
  WITH pre AS (SELECT * FROM f WHERE ts < gs),
  win AS (SELECT condition_id, sum(p0 * shares) / sum(shares) AS c FROM pre WHERE ts >= gs - {window}
          GROUP BY condition_id),
  last AS (SELECT condition_id, arg_max(p0, ts) AS c FROM pre GROUP BY condition_id)
  SELECT last.condition_id, coalesce(win.c, last.c) AS close0 FROM last LEFT JOIN win USING (condition_id);
CREATE OR REPLACE TABLE series AS SELECT condition_id, ts, p0 FROM f ORDER BY condition_id, ts;
CREATE OR REPLACE TABLE picks AS
  SELECT wallet, tid, any_value(condition_id) AS condition_id, any_value(outcome_index) AS outcome_index,
         any_value(sport) AS sport, any_value(gs) AS gs, any_value(payout) AS payout,
         sum(usdc) FILTER (WHERE side = 'B') AS buy_usdc, sum(shares) FILTER (WHERE side = 'B') AS buy_shares,
         coalesce(sum(shares) FILTER (WHERE side = 'S'), 0) AS sell_shares,
         sum(usdc) FILTER (WHERE side = 'B' AND role = 'm') AS maker_usdc,
         min(ts) FILTER (WHERE side = 'B') AS first_ts
  FROM f WHERE ts < gs GROUP BY wallet, tid
  HAVING sum(usdc) FILTER (WHERE side = 'B') >= 5;
CREATE OR REPLACE TABLE lagged AS
  SELECT p.wallet, p.tid, s.p0 AS lag0
  FROM picks p ASOF LEFT JOIN series s ON p.condition_id = s.condition_id AND s.ts <= least(p.first_ts + {lag}, p.gs - 1);
CREATE OR REPLACE TABLE scored AS
  SELECT p.*, p.buy_usdc / p.buy_shares AS avg_price,
         CASE WHEN p.outcome_index = 0 THEN c.close0 ELSE 1 - c.close0 END AS close,
         CASE WHEN p.outcome_index = 0 THEN l.lag0 ELSE 1 - l.lag0 END AS lag_price
  FROM picks p JOIN closes c USING (condition_id) LEFT JOIN lagged l USING (wallet, tid);
CREATE OR REPLACE TABLE kept AS
  SELECT *, 100 * (close - avg_price) AS raw_clv, 100 * (close - lag_price) AS lag_clv,
         buy_shares * payout - buy_usdc AS pnl
  FROM scored
  WHERE payout IS NOT NULL AND payout <> 0.5 AND sell_shares < 0.5 * buy_shares AND avg_price < 0.97
    AND abs(avg_price - close) < 0.25 AND close > 0.01 AND close < 0.99;
CREATE OR REPLACE TABLE sides AS
  SELECT wallet, count(*) FILTER (WHERE n > 1) AS both_sides
  FROM (SELECT wallet, condition_id, count(DISTINCT outcome_index) AS n FROM picks GROUP BY 1, 2) GROUP BY wallet;
SELECT k.wallet, count(*) AS n, sum(buy_usdc) AS staked, sum(pnl) AS pnl, sum(pnl) / sum(buy_usdc) AS roi,
       avg(raw_clv) AS raw_clv, avg(lag_clv) AS lag_clv, stddev_samp(lag_clv) / sqrt(count(lag_clv)) AS lag_se,
       count(lag_clv) AS n_lag, median(buy_usdc) AS median_stake,
       coalesce(sum(maker_usdc), 0) / sum(buy_usdc) AS maker_share, any_value(s.both_sides) AS both_sides,
       mode(sport) AS top_sport, count(DISTINCT sport) AS sports, max(gs) AS last_game
FROM kept k LEFT JOIN sides s USING (wallet)
GROUP BY k.wallet
HAVING count(*) >= {min_n}
ORDER BY lag_clv DESC
"""


def board(cat: Path, fills_glob: str, min_n: int = 20):
    import duckdb
    # The tape is ~100M fill rows: work in an on-disk database so DuckDB can spill instead of running out of memory.
    # Scratch space defaults to a fresh system temp directory, removed afterwards, so nothing lands in the repo.
    base = os.environ.get("TAPE_BOARD_TMP")
    tmp = Path(base) if base else Path(tempfile.mkdtemp(prefix="tape_board_"))
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / "board.duckdb").unlink(missing_ok=True)
    con = duckdb.connect(str(tmp / "board.duckdb"))
    con.execute(f"SET temp_directory = '{tmp}'")
    con.execute("SET preserve_insertion_order = false")
    con.execute(f"SET threads = {os.environ.get('TAPE_BOARD_THREADS', '4')}")
    con.execute(f"SET memory_limit = '{os.environ.get('TAPE_BOARD_MEM', '4GB')}'")
    *setup, final = [s for s in SQL.format(cat=cat, fills=fills_glob, window=CLOSE_WINDOW, lag=LAG,
                                           min_n=min_n).split(";") if s.strip()]
    for s in setup:
        con.execute(s)
    df = con.execute(final).df()
    con.close()
    if base:
        (tmp / "board.duckdb").unlink(missing_ok=True)
    else:
        shutil.rmtree(tmp, ignore_errors=True)
    df["shrunk_edge"] = df["lag_clv"] * df["n_lag"] / (df["n_lag"] + 150)
    t = df["lag_clv"] / df["lag_se"]
    df["role"] = "neutral"
    df.loc[(df["n_lag"] >= MIN_PICKS) & (t > 1.96), "role"] = "tail"
    df.loc[(df["n_lag"] >= MIN_PICKS) & (t < -1.96) & (df["pnl"] < 0), "role"] = "fade"
    df.loc[df["n_lag"] < MIN_PICKS, "role"] = "thin"
    return df


def tracked_wallets() -> dict[str, str]:
    """wallet -> 'tracked' or 'removed', from the database (read-only); empty without DATABASE_URL."""
    if not os.environ.get("DATABASE_URL"):
        return {}
    from .common import connect_readonly
    conn = connect_readonly()
    out = {w.lower(): "removed" for (w,) in conn.execute("SELECT wallet FROM removed_wallets")}
    out.update({w.lower(): "tracked" for (w,) in conn.execute("SELECT wallet FROM sources")})
    conn.close()
    return out


def summarize(df, known: dict[str, str], top: int | None = None) -> dict:
    """Every untracked tail, best shrunk edge first (top caps the list if given)."""
    df = df.assign(status=df["wallet"].map(known).fillna("untracked" if known else "unknown"))
    tails = df[df["role"] == "tail"]
    cols = ["wallet", "n", "n_lag", "lag_clv", "lag_se", "raw_clv", "roi", "pnl", "staked", "median_stake",
            "maker_share", "both_sides", "top_sport", "status"]
    # Hand off only wallets nobody has tracked or removed, and only those in profit (Hasan, Dec 2026).
    best = tails[tails["status"].isin(["untracked", "unknown"]) & (tails["pnl"] > 0)].sort_values("shrunk_edge", ascending=False)
    best = best if top is None else best.head(top)
    return {
        "wallets": int(len(df)), "wallets_50plus": int((df["n_lag"] >= MIN_PICKS).sum()),
        "roles": df["role"].value_counts().to_dict(),
        "tails_by_status": tails["status"].value_counts().to_dict(),
        "top_untracked_tails": json.loads(best[cols].round(4).to_json(orient="records")),
    }, df


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shard", type=int, default=0)
    ap.add_argument("--of", type=int, default=1)
    ap.add_argument("--local", action="store_true")
    a = ap.parse_args()
    WORK.mkdir(parents=True, exist_ok=True)
    if not a.local:
        from sbmodel.release import Release
        rel = Release("tape", "Sports tape", "")
        for name, asset in rel.assets().items():
            if (name.startswith(("fills-", "pfills-")) or name == "catalogue.csv.gz") and not (WORK / name).exists():
                rel.download(asset, WORK / name)
    df = board(WORK / "catalogue.csv.gz", str(WORK / "*fills-*.csv.gz"))
    out, df = summarize(df, tracked_wallets())
    OUT.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUT / "tape_board.csv.gz", index=False)
    text = json.dumps(out, indent=2, default=str)
    (OUT / "tape_board.json").write_text(text)     # the workflow's collect job keeps OUT on the branch
    RES.mkdir(exist_ok=True)
    (RES / "tape_board.json").write_text(text)
    emit("TAPE_BOARD", {k: v for k, v in out.items() if k != "top_untracked_tails"})


if __name__ == "__main__":
    main()
