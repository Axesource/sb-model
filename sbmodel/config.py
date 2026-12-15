"""Settings. Everything can be overridden with an environment variable of the same name."""
import os
from pathlib import Path


def _env(name, default, cast=str):
    v = os.environ.get(name)
    return cast(v) if v not in (None, "") else default


DATABASE_URL = _env("DATABASE_URL", "")

DATA_API = _env("PM_DATA_API", "https://data-api.polymarket.com")
GAMMA_API = _env("PM_GAMMA_API", "https://gamma-api.polymarket.com")
CLOB_API = _env("PM_CLOB_API", "https://clob.polymarket.com")     # order books, for the card's fill check

# Bankroll (phase 1 sizing reads these).
BANKROLL = _env("BANKROLL", 10_000.0, float)
UNIT = _env("UNIT", 100.0, float)

# Discovery
# Ranked wallets found on these boards turn out tails 2 to 4 times as often as the ones found in big games (Dec 14:
# 17% of the all-time board's, 11% of the month's and week's, 4% from big games), so the recent boards go deeper
# since settled neutral wallets started leaving (sbmodel/cleanup.py) to make the room.
LEADERBOARD_BOARDS = [  # (time_period, sort_by, how many wallets)
    ("month", "PNL", _env("LB_MONTH_PNL", 1000, int)),
    ("all", "PNL", _env("LB_ALL_PNL", 1000, int)),
    ("month", "VOLUME", _env("LB_MONTH_VOLUME", 300, int)),
    ("week", "PNL", _env("LB_WEEK_PNL", 500, int)),
]
# Wallet lists kept in the repo, one CSV per source (wallets/<source>.csv: address, then name); each wallet is
# added with discovered_via "list:<source>".
WALLET_LIST_DIR = _env("WALLET_LIST_DIR", str(Path(__file__).resolve().parent.parent / "wallets"))
LOSER_EVENT_DAYS = _env("LOSER_EVENT_DAYS", 14, int)       # look back this far for big settled games
LOSER_EVENTS = _env("LOSER_EVENTS", 40, int)               # how many of the biggest games to walk
LOSER_MIN_TRADE_USDC = _env("LOSER_MIN_TRADE_USDC", 1000.0, float)

# Sync
LOOKBACK_DAYS = _env("LOOKBACK_DAYS", 90, int)
# Games that started more than this many days ago are deleted each night, with their picks and price
# histories (0 = keep everything; 100 since Hasan chose trimming on Dec 13). Scoring reads only the last
# LOOKBACK_DAYS, so nothing it uses goes.
RETAIN_DAYS = _env("RETAIN_DAYS", 100, int)
# Rows a trim deletes are kept as gzipped CSVs, written here and attached to this release of the repository.
ARCHIVE_DIR = _env("ARCHIVE_DIR", "archive")
ARCHIVE_RELEASE = _env("ARCHIVE_RELEASE", "archive")
MAX_FILLS_PER_WALLET_RUN = _env("MAX_FILLS_PER_WALLET_RUN", 25_000, int)
# Past that cap a wallet is "heavy": the rest of its feed is read keeping only trades on games, or, if the
# feed is too long, its positions name the games it bet and only those games' trades are read. A wallet over
# these limits even so is a bot and is dropped.
HEAVY_MAX_POSITIONS = _env("HEAVY_MAX_POSITIONS", 30_000, int)
HEAVY_MAX_FILLS = _env("HEAVY_MAX_FILLS", 150_000, int)
HEAVY_MAX_STREAM = _env("HEAVY_MAX_STREAM", 400_000, int)  # longest trade feed read in full (all markets)
HEAVY_WORKERS = _env("HEAVY_WORKERS", 2, int)              # heavy wallets read at the same time
RUN_BUDGET_MINUTES = _env("RUN_BUDGET_MINUTES", 300, int)  # stop starting new work after this
# Past this database size, sync stops reading wallets in full for the first time (new ones and heavy ones not
# read yet) and only updates the rest, so the free plan's 500 MB never fills up.
DB_STOP_NEW_MB = _env("DB_STOP_NEW_MB", 440, int)
# Wallets sent by hand for review are read in full up to this size: a few hand-picked wallets take well under
# 1 MB each, and a review is no use if the wallet isn't read.
DB_REVIEW_MAX_MB = _env("DB_REVIEW_MAX_MB", 485, int)
WORKERS = _env("WORKERS", 8, int)

# Picks / scoring
MIN_PICK_USDC = _env("MIN_PICK_USDC", 5.0, float)          # ignore dust positions
LAG_SECONDS = _env("LAG_SECONDS", 600, int)                # our alert delay for lagged CLV
MIN_SETTLED = _env("MIN_SETTLED", 50, int)                 # bets needed to be ranked
BIG_AVG_BET = _env("BIG_AVG_BET", 10000, float)            # a big bettor's bets average this much or more...
BIG_MIN_BETS = _env("BIG_MIN_BETS", 5, int)                # ...and it is a tail from this many (Dec 15, Hasan)
# Consistent winners (Dec 15, Hasan), counted as holds: this many settled bets, won at this rate or better...
WINNER_MIN_SETTLED = _env("WINNER_MIN_SETTLED", 100, int)
WINNER_WIN_RATE = _env("WINNER_WIN_RATE", 0.70, float)
WINNER_MIN_ROI = _env("WINNER_MIN_ROI", 0.05, float)        # ...clearly up: this ROI and this many dollars...
WINNER_MIN_PNL = _env("WINNER_MIN_PNL", 1000, float)
WINNER_MAX_PRICE = _env("WINNER_MAX_PRICE", 0.70, float)    # ...and not mostly favourites: median price at most this
SHRINK_K = _env("SHRINK_K", 150, int)                      # shrunk edge = clv * n / (n + k)
# A tail's rating blends its closing-line edge with its results (ROI in cents per share, shrunk much harder:
# a win or loss swings ~45c a share where the closing line moves ~5c, so results need far more bets to mean much).
CLV_WEIGHT = _env("CLV_WEIGHT", 0.6, float)               # rating = w * shrunk CLV + (1 - w) * shrunk results
RESULTS_K = _env("RESULTS_K", 1000, int)                  # shrunk results = results * n_eff / (n_eff + k)
PRICE_WINDOW_DAYS = _env("PRICE_WINDOW_DAYS", 14, int)     # price history fetched before game start
# Sides and totals (and their esports equivalents): the only markets scored, so the only ones priced.
# Player props, halves, corners, exact scores and the like trade so thinly that the quoted price sits
# 10-16c from where people actually trade, so CLV there is noise.
MAIN_LINES = ("moneyline", "spreads", "totals", "child_moneyline", "map_handicap", "both_teams_to_score")
