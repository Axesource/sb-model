"""Book check: the card's NFL moneyline bets measured against the sportsbooks' closing line (nflverse), not only
against Polymarket's own close.

The replay's CLV is Polymarket's last price before the start less what we paid. Polymarket's sports books are thin, so
that close could itself be off. nflverse records each game's closing moneylines; with the margin taken out they give
a second, independent fair price at the start. This study asks:

1. How far is Polymarket's close from the books' no-vig close, side by side?
2. The bets the card would make (each side the first time its edge reaches the margin, 2 points): their CLV against
   Polymarket's close and against the books' close, with the ROI.

The closing line is known only at the start, so it is a yardstick here, never an input to the bet (that would be
look-ahead). Inputs: the replay's cards (`--cards`, default research/results/signal_cards_main.csv.gz, written by
signal.py) and the markets dump (`--markets`, default research/data/markets.csv.gz, written by extract.py).
Output: results/book_check.json. Needs `pip install -r research/requirements-data.txt`.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from sbmodel import espn as E

from . import sportsdata as SD

RES = Path(__file__).parent / "results"
MARGIN = 0.02  # model_params.min_edge_pts, as a chance


def summary(x: pd.Series) -> dict:
    x = x.dropna()
    n = len(x)
    return {"n": n, "mean": round(float(x.mean()), 4) if n else None,
            "se": round(float(x.std(ddof=1) / np.sqrt(n)), 4) if n > 1 else None}


def attach_book(cards: pd.DataFrame, markets: pd.DataFrame, games: pd.DataFrame) -> pd.DataFrame:
    """Each card row with the books' no-vig closing chance for its side (book_p), where the game matches."""
    mk = markets.set_index("condition_id")
    book: dict[tuple[str, int], float | None] = {}
    for cid, oi in cards[["condition_id", "outcome_index"]].drop_duplicates().itertuples(index=False):
        if cid not in mk.index:
            continue
        m = mk.loc[cid]
        outcomes = json.loads(m["outcomes"]) if isinstance(m["outcomes"], str) else list(m["outcomes"])
        teams = E.teams_of(m["event_title"]) or outcomes[:2]
        g = SD.match(games, teams, int(m["gs"]))
        if g is None or int(oi) >= len(outcomes):
            continue
        ours = outcomes[int(oi)]
        # Which title team is our outcome? Polymarket's moneyline outcomes are the two team names.
        side_is = 0 if E.name_score(ours, [teams[0]]) >= E.name_score(ours, [teams[1]]) else 1
        book[(cid, int(oi))] = SD.book_chance(g, team_is_home=(side_is == g["home_is"]))
    key = list(zip(cards["condition_id"], cards["outcome_index"].astype(int)))
    return cards.assign(book_p=[book.get(k) for k in key]).astype({"book_p": float})


def run(cards: pd.DataFrame, markets: pd.DataFrame, games: pd.DataFrame) -> dict:
    c = cards[(cards["sport"] == "nfl") & (cards["market_type"] == "moneyline")]
    c = attach_book(c, markets, games)
    # A close at 0 or 1 is a price read after the game was decided, not a close: about 5% of the replay's sides
    # (12% of the NFL card rows) have one, and they are left out of every CLV here.
    c = c.assign(close_ok=c["close"].between(0.01, 0.99))
    sides = c.sort_values("T").drop_duplicates(["condition_id", "outcome_index"])
    matched = sides[sides["book_p"].notna() & sides["close_ok"]]
    gap = 100 * (matched["close"] - matched["book_p"])
    bets = c[c["edge"] >= MARGIN].sort_values("T").drop_duplicates(["condition_id", "outcome_index"])
    bets = bets[bets["book_p"].notna()]
    ok = bets[bets["close_ok"]]
    out = {
        "sides": int(len(sides)), "sides_matched": int(len(matched)),
        "sides_bad_close": int((~sides["close_ok"]).sum()),
        "close_vs_book_pts": {**summary(gap), "mean_abs": round(float(gap.abs().mean()), 3) if len(gap) else None,
                              "corr": round(float(matched["close"].corr(matched["book_p"])), 4) if len(gap) > 2 else None},
        "bets": {
            "n": int(len(bets)), "n_bad_close": int(len(bets) - len(ok)),
            "clv_pm_close_pts": summary(100 * (ok["close"] - ok["cost"])),
            "clv_book_close_pts": summary(100 * (bets["book_p"] - bets["cost"])),
            "clv_book_close_pts_same_bets": summary(100 * (ok["book_p"] - ok["cost"])),
            "roi": summary(bets["profit"]),
            "book_agrees_share": round(float((bets["book_p"] > bets["cost"]).mean()), 3) if len(bets) else None,
        },
    }
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cards", default=str(RES / "signal_cards_main.csv.gz"))
    ap.add_argument("--markets", default="research/data/markets.csv.gz")
    a = ap.parse_args()
    cards = pd.read_csv(a.cards)
    markets = pd.read_csv(a.markets)
    nfl = cards[cards["sport"] == "nfl"]
    seasons = sorted({SD.season_of("nfl", int(t)) for t in nfl["gs"]})
    out = run(cards, markets, SD.nfl_games(seasons))
    RES.mkdir(exist_ok=True)
    (RES / "book_check.json").write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
