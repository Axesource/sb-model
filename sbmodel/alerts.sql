-- Bet alerts: a message in the project each time the model logs a new staked paper bet (Hasan, Dec 14: "I want
-- to know every time a new bet is placed with a confidence rating from 0-100"). A Claude scheduled task calls
-- claim_bet_alerts() right after each refresh; it returns the staked bets that haven't been sent, marks them sent,
-- and the task posts them. That includes a bet logged in the last 24 hours whose game started before the task ran,
-- its time then ending "already started" (until Dec 16 such a bet was never sent: two $100 bets on Dec 15). $0
-- bets (Kelly says no stake) and the fast trigger's signals (hundreds a day, no confidence score) aren't sent. The
-- run that logs a bet also pushes it to the phone at once (sbmodel/notify.py). Apply by hand, like dispatch.sql.
CREATE TABLE IF NOT EXISTS bet_alerts (
    token_id   text PRIMARY KEY,
    alerted_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE bet_alerts ENABLE ROW LEVEL SECURITY;   -- no policies: only the owner reads it

CREATE OR REPLACE FUNCTION claim_bet_alerts()
RETURNS TABLE (token_id text, starts text, sport text, game text, bet text, how text, stake double precision,
               edge_pts double precision, confidence integer, model_pct numeric, market_pct numeric,
               backed_by text, against text)
LANGUAGE sql VOLATILE AS $$
    WITH fresh AS (
        INSERT INTO bet_alerts (token_id)
        SELECT p.token_id FROM paper_picks p
        WHERE p.is_pick AND p.stake > 0 AND (p.game_start > now() OR p.logged_at > now() - interval '24 hours')
        ON CONFLICT ON CONSTRAINT bet_alerts_pkey DO NOTHING
        RETURNING bet_alerts.token_id
    )
    SELECT pp.token_id,
           to_char(pp.game_start AT TIME ZONE 'America/Toronto', 'Dy FMHH12:MI AM')
               || CASE WHEN pp.game_start <= now() THEN ', already started' ELSE '' END,
           upper(pp.sport),
           pp.event_title,
           CASE
               WHEN pp.market_type IN ('spreads', 'map_handicap') AND q.qline IS NOT NULL
                   THEN pp.outcome || ' ' || CASE WHEN t.tline > 0 THEN '+' ELSE '' END || t.tline::text
               WHEN pp.market_type = 'totals' THEN pp.outcome || ' ' || coalesce(pp.line::text, '')
               WHEN pp.market_type = 'both_teams_to_score' THEN 'Both teams to score: ' || pp.outcome
               WHEN pp.question ~* '^Will .* end in a draw'
                   THEN CASE WHEN pp.outcome = 'Yes' THEN 'Draw' ELSE 'No draw' END
               WHEN pp.question ~* '^Will .* win'
                   THEN regexp_replace(pp.question, '^Will (.*?) win.*$', '\1', 'i')
                        || CASE WHEN pp.outcome = 'Yes' THEN ' to win' ELSE ' not to win' END
               ELSE pp.outcome || ' to win'
           END,
           CASE WHEN pp.entry = 'bid' THEN 'resting buy at ' ELSE 'buy at ' END
               || rtrim(rtrim(to_char(pp.price * 100, 'FM990.0'), '0'), '.') || '¢',
           pp.stake, pp.edge_pts, pp.confidence,
           round((100 * pp.p_model)::numeric, 1), round((100 * pp.mid)::numeric, 1),
           pp.backed_by, nullif(pp.against, '')
    FROM fresh
    JOIN paper_picks pp ON pp.token_id = fresh.token_id
    CROSS JOIN LATERAL (SELECT substring(pp.question FROM '\(([-+]?[0-9.]+)\)')::numeric AS qline) q
    CROSS JOIN LATERAL (SELECT CASE WHEN position(pp.outcome IN pp.question) > 0 THEN q.qline
                                    ELSE -q.qline END AS tline) t
    ORDER BY pp.game_start, pp.event_title, pp.question
$$;

DO $$
BEGIN
    REVOKE ALL ON FUNCTION claim_bet_alerts() FROM PUBLIC;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON bet_alerts FROM anon, authenticated;
        REVOKE ALL ON FUNCTION claim_bet_alerts() FROM anon, authenticated;
    END IF;
END $$;
