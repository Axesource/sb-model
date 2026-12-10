"""The Claude dashboard's snapshots (schema dash, built by init-db). The page reads small tables, so it loads
quickly even when the database is slow; this takes them again from the live views after scoring.

One transaction: a reader keeps seeing the previous snapshot until this commits, and is never blocked.
"""
from __future__ import annotations


def refresh(conn) -> dict:
    conn.commit()
    try:
        conn.execute("DELETE FROM dash.leaderboard_snap")
        wallets = conn.execute("INSERT INTO dash.leaderboard_snap SELECT * FROM dash.leaderboard_live").rowcount
        conn.execute("DELETE FROM dash.positions_snap")
        positions = conn.execute("INSERT INTO dash.positions_snap SELECT * FROM dash.positions_live").rowcount
        conn.execute("UPDATE dash.snap_meta SET taken_at = now()")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"leaderboard": wallets, "positions": positions}
