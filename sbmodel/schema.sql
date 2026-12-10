-- SB Model: Polymarket tracker schema (phase 0/1). Safe to run repeatedly.

CREATE TABLE IF NOT EXISTS sources (
    wallet          text PRIMARY KEY,           -- lowercase 0x proxy wallet
    kind            text NOT NULL DEFAULT 'polymarket',
    name            text,
    x_handle        text,
    discovered_via  text[] NOT NULL DEFAULT '{}',
    first_seen      timestamptz NOT NULL DEFAULT now(),
    last_synced_ts  bigint NOT NULL DEFAULT 0,  -- epoch seconds of newest fill stored
    last_sync_at    timestamptz,
    sync_capped     boolean NOT NULL DEFAULT false,
    cluster         integer,
    active          boolean NOT NULL DEFAULT true
);

CREATE TABLE IF NOT EXISTS markets (
    condition_id    text PRIMARY KEY,
    question        text,
    event_slug      text,
    event_title     text,
    sport           text,
    market_type     text,                       -- Gamma sportsMarketType (moneyline, spreads, totals, ...)
    line            numeric,
    game_start      timestamptz,
    is_game         boolean NOT NULL DEFAULT false,
    outcomes        jsonb,
    token_ids       text[],
    neg_risk        boolean,
    fee_rate        numeric NOT NULL DEFAULT 0,
    closed          boolean NOT NULL DEFAULT false,
    payouts         numeric[],                  -- per outcome, set when resolved
    updated_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS markets_game_start ON markets (game_start);

CREATE TABLE IF NOT EXISTS tokens (
    token_id        text PRIMARY KEY,
    condition_id    text NOT NULL REFERENCES markets(condition_id),
    outcome_index   integer NOT NULL,
    outcome         text
);

-- v0.1 stored every raw fill, which outgrows Supabase's free 500 MB. Migrate to per-bet totals:
-- drop the old tables and resync from scratch.
DO $$
BEGIN
    IF to_regclass('public.fills') IS NOT NULL THEN
        DROP TABLE fills;
        DROP TABLE IF EXISTS picks;
        DROP TABLE IF EXISTS price_fetches;
        DROP TABLE IF EXISTS scores;
        UPDATE sources SET last_synced_ts = 0, last_sync_at = NULL, sync_capped = false;
    END IF;
END $$;

-- One row per wallet per outcome token on a sports game: running totals of its fills,
-- split into pre-game (the "pick" we score and could copy) and in-play.
-- A row with buy_usdc >= MIN_PICK_USDC is a pick. The market is found through tokens.
CREATE TABLE IF NOT EXISTS picks (
    wallet          text NOT NULL,
    token_id        text NOT NULL REFERENCES tokens(token_id),
    first_at        bigint,                     -- first pre-game buy
    last_at         bigint,                     -- last pre-game buy
    buy_shares      double precision NOT NULL DEFAULT 0,
    buy_usdc        double precision NOT NULL DEFAULT 0,  -- stake
    sell_shares     double precision NOT NULL DEFAULT 0,  -- pre-game sells
    sell_usdc       double precision NOT NULL DEFAULT 0,
    avg_price       double precision,
    n_fills         integer NOT NULL DEFAULT 0,           -- pre-game fills
    inplay_fills    integer NOT NULL DEFAULT 0,
    live_buy_shares double precision NOT NULL DEFAULT 0,  -- in-play, kept for P&L checks only
    live_buy_usdc   double precision NOT NULL DEFAULT 0,
    live_sell_shares double precision NOT NULL DEFAULT 0,
    live_sell_usdc  double precision NOT NULL DEFAULT 0,
    fee_est         double precision NOT NULL DEFAULT 0,  -- taker fee if all pre-game buys were taker
    lag_price       double precision,           -- price available LAG seconds after first entry
    close_price     double precision,           -- last price before game start
    raw_clv         double precision,           -- close - avg_price, in points (x100)
    lag_clv         double precision,           -- close - lag_price, in points
    payout          double precision,           -- 0 / 0.5 / 1 when settled
    pnl             double precision,           -- pre-game position held to settlement, after fee_est
    settled         boolean NOT NULL DEFAULT false,
    updated_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (wallet, token_id)
);
CREATE INDEX IF NOT EXISTS picks_token ON picks (token_id);

-- One price-history fetch per token after its game starts (/v2/prices-history).
-- Only the closing price is kept; each pick's lagged price is written onto the pick.
CREATE TABLE IF NOT EXISTS price_fetches (
    token_id        text PRIMARY KEY,
    window_start    bigint NOT NULL,
    window_end      bigint NOT NULL,
    n_points        integer NOT NULL,
    close_price     numeric,
    fetched_at      timestamptz NOT NULL DEFAULT now()
);

-- Nightly per-wallet scores.
CREATE TABLE IF NOT EXISTS scores (
    wallet          text NOT NULL,
    day             date NOT NULL,
    n_picks         integer NOT NULL,
    n_settled       integer NOT NULL,
    n_clv           integer NOT NULL,
    wins            integer NOT NULL,
    losses          integer NOT NULL,
    pushes          integer NOT NULL,
    staked          numeric NOT NULL,
    pnl             numeric NOT NULL,
    roi             numeric,
    raw_clv         numeric,
    lag_clv         numeric,
    lag_clv_se      numeric,
    shrunk_edge     numeric,
    median_stake    numeric,
    by_sport        jsonb,
    flags           text[] NOT NULL DEFAULT '{}',
    eligible        boolean NOT NULL,
    role            text NOT NULL,              -- tail / fade / neutral / excluded / thin
    PRIMARY KEY (wallet, day)
);

-- Later phases (created now so the schema matches the plan).
CREATE TABLE IF NOT EXISTS signals (
    id              bigserial PRIMARY KEY,
    day             date NOT NULL,
    condition_id    text NOT NULL,
    token_id        text NOT NULL,
    p_fair          numeric, p numeric, cost numeric, edge numeric,
    strength        integer, stake numeric, claude_adj integer, reason text,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS bets (
    id              bigserial PRIMARY KEY,
    signal_id       bigint REFERENCES signals(id),
    paper           boolean NOT NULL DEFAULT true,
    fill_price      numeric, size numeric, result numeric, pnl numeric,
    created_at      timestamptz NOT NULL DEFAULT now()
);
