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

-- Raw fills from /v2/activity (TRADE rows only).
CREATE TABLE IF NOT EXISTS fills (
    wallet          text NOT NULL,
    tx_hash         text NOT NULL,
    token_id        text NOT NULL,
    side            text NOT NULL,              -- BUY / SELL
    price           numeric NOT NULL,
    size            numeric NOT NULL,           -- shares
    usdc            numeric NOT NULL,
    ts              bigint NOT NULL,
    condition_id    text NOT NULL,
    PRIMARY KEY (wallet, tx_hash, token_id, side, price, size)
);
CREATE INDEX IF NOT EXISTS fills_wallet_token ON fills (wallet, token_id);
CREATE INDEX IF NOT EXISTS fills_condition ON fills (condition_id);

-- One pick = one wallet's pre-game position in one outcome token.
CREATE TABLE IF NOT EXISTS picks (
    wallet          text NOT NULL,
    token_id        text NOT NULL,
    condition_id    text NOT NULL,
    first_at        bigint NOT NULL,            -- first pre-game buy
    last_at         bigint NOT NULL,            -- last pre-game buy
    buy_shares      numeric NOT NULL,
    buy_usdc        numeric NOT NULL,           -- stake
    sell_shares     numeric NOT NULL DEFAULT 0, -- pre-game sells
    sell_usdc       numeric NOT NULL DEFAULT 0,
    avg_price       numeric NOT NULL,
    n_fills         integer NOT NULL,
    inplay_fills    integer NOT NULL DEFAULT 0,
    fee_est         numeric NOT NULL DEFAULT 0, -- taker fee if all fills were taker
    lag_price       numeric,                    -- price available LAG seconds after first entry
    close_price     numeric,                    -- last price before game start
    raw_clv         numeric,                    -- close - avg_price, in points (x100)
    lag_clv         numeric,                    -- close - lag_price, in points
    payout          numeric,                    -- 0 / 0.5 / 1 when settled
    pnl             numeric,                    -- held to settlement, after fee_est
    settled         boolean NOT NULL DEFAULT false,
    updated_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (wallet, token_id)
);
CREATE INDEX IF NOT EXISTS picks_condition ON picks (condition_id);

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
