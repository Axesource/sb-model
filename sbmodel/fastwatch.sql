-- Fast trigger, paper only (supabase/functions/tail-watch). Every minute, pg_cron calls the tail-watch Edge Function,
-- which reads the newest trades of every tail (and, before Dec 15, lighter tail, now a hold) and paper-bets a side the
-- first time one of them buys it before the game. Nothing here places an order. Safe to run repeatedly.

-- Each watched wallet's newest trade seen (epoch seconds).
CREATE TABLE IF NOT EXISTS fast_watch (
    wallet      text PRIMARY KEY,
    last_ts     bigint NOT NULL,
    checked_at  timestamptz NOT NULL DEFAULT now()
);

-- Every pre-game buy the watcher saw by a tail on a side or total of a game (kept 30 days).
CREATE TABLE IF NOT EXISTS fast_trades (
    wallet       text NOT NULL,
    token_id     text NOT NULL,
    ts           bigint NOT NULL,             -- the trade (block time)
    condition_id text NOT NULL,
    price        double precision,
    shares       double precision,
    usdc         double precision,
    seen_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (wallet, token_id, ts)
);

-- One paper bet per market: the first side a tail buys before the game, at the ask when the watcher saw it.
-- The order-book recorder (sbmodel/books.sql, view book_watch) reads token_id, condition_id and game_start: re-run
-- books.sql if any of them changes.
CREATE TABLE IF NOT EXISTS fast_signals (
    id           bigserial PRIMARY KEY,
    condition_id text NOT NULL UNIQUE,
    token_id     text NOT NULL UNIQUE,
    other_token  text,
    outcome      text,
    sport        text,
    market_type  text,
    question     text,
    event_title  text,
    game_start   timestamptz NOT NULL,
    wallet       text NOT NULL,               -- the tail whose buy set it off
    name         text,
    role         text,
    rating       double precision,
    trade_ts     bigint NOT NULL,             -- their first buy on this side
    trade_price  double precision,
    trade_usdc   double precision,            -- their buys on this side when the bet was placed
    detected_at  timestamptz NOT NULL DEFAULT now(),
    bid          double precision,
    ask          double precision,            -- the paper bet's price
    fee_rate     double precision NOT NULL DEFAULT 0,
    stake        double precision NOT NULL,   -- paper dollars
    backers      text[] NOT NULL DEFAULT '{}',   -- other tails that bought this side afterwards
    against      text[] NOT NULL DEFAULT '{}',   -- tails that bought the other side afterwards
    close_price  double precision,            -- last price before the game started
    clv          double precision,            -- (close - ask) x 100, cents per share
    clv_mid      double precision,            -- (close - midpoint when seen) x 100
    payout       double precision,            -- 1 / 0 / 0.5 once settled
    pnl          double precision,            -- after the taker fee
    settled      boolean NOT NULL DEFAULT false,
    graded_at    timestamptz
);
-- Costs: what's left after the taker fee (fee_rate x p x (1 - p) a share), and the same bet made as a maker: a buy
-- resting at the bid (no fee), counted as filled if the price traded at or below it before the start.
ALTER TABLE fast_signals ADD COLUMN IF NOT EXISTS clv_net double precision;      -- (close - ask - fee) x 100
ALTER TABLE fast_signals ADD COLUMN IF NOT EXISTS maker_filled boolean;
ALTER TABLE fast_signals ADD COLUMN IF NOT EXISTS clv_maker double precision;    -- (close - bid) x 100, if filled
ALTER TABLE fast_signals ADD COLUMN IF NOT EXISTS pnl_maker double precision;    -- if filled
-- The buy that took the tail's money on the side past the threshold (how late we were is measured from it), and where
-- the bid and ask came from: 'clob' (the exchange's book at that moment) or 'gamma' (its copy, if the book failed).
ALTER TABLE fast_signals ADD COLUMN IF NOT EXISTS trigger_ts bigint;
ALTER TABLE fast_signals ADD COLUMN IF NOT EXISTS book_src text;
CREATE INDEX IF NOT EXISTS fast_signals_game ON fast_signals (game_start);
-- How the bet went in (ask 6): 'ask' took the ask, to Dec 14; 'bid' is a resting buy at the best bid, cancelled at
-- the start, which books no taker P&L (pnl stays empty; clv and clv_net still say what taking would have got).
ALTER TABLE fast_signals ADD COLUMN IF NOT EXISTS entry text;
UPDATE fast_signals SET entry = 'ask' WHERE entry IS NULL;

-- One row per watcher run (kept 7 days): how it went.
CREATE TABLE IF NOT EXISTS fast_runs (
    at          timestamptz NOT NULL DEFAULT now(),
    ms          integer,
    wallets     integer,
    trades      integer,                      -- new pre-game buys on sides and totals
    signals     integer,                      -- paper bets placed
    graded      integer,
    settled     integer,
    error       text
);
CREATE INDEX IF NOT EXISTS fast_runs_at ON fast_runs (at);

-- The paper bets with their results, newest first (what the page or a report reads).
CREATE OR REPLACE VIEW fast_report AS
SELECT id, to_char(game_start AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS game_start, sport, event_title,
       question, outcome, market_type, name, role, round(rating::numeric, 2)::float8 AS rating,
       to_char(to_timestamp(trade_ts) AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS tail_bought_at,
       round(trade_price::numeric, 3)::float8 AS tail_price,
       round(extract(epoch FROM detected_at - to_timestamp(coalesce(trigger_ts, trade_ts))))::int AS seconds_late,
       round(ask::numeric, 3)::float8 AS paper_price, stake,
       round(close_price::numeric, 3)::float8 AS close_price, round(clv::numeric, 2)::float8 AS clv,
       round(clv_mid::numeric, 2)::float8 AS clv_mid, payout, round(pnl::numeric, 2)::float8 AS pnl,
       cardinality(backers) AS backers, cardinality(against) AS against, settled,
       round(clv_net::numeric, 2)::float8 AS clv_after_fee, maker_filled,
       round(clv_maker::numeric, 2)::float8 AS clv_maker, round(pnl_maker::numeric, 2)::float8 AS pnl_maker,
       book_src, entry,
       round((CASE WHEN entry = 'bid' THEN pnl_maker ELSE pnl END)::numeric, 2)::float8 AS bet_pnl
FROM fast_signals ORDER BY detected_at DESC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon')
       AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON fast_watch, fast_trades, fast_signals, fast_runs, fast_report FROM anon, authenticated;
        REVOKE ALL ON SEQUENCE fast_signals_id_seq FROM anon, authenticated;
    END IF;
END $$;
