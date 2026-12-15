-- The dispatcher (supabase/functions/dispatcher): pg_cron calls it at 23 minutes past every hour, and at the slot
-- hours (Toronto time, listed in the function) it starts the GitHub run due then, because GitHub's own schedule
-- fires its slots hours late. Apply once (SQL editor or the Supabase connector); init-db doesn't touch it, as
-- with books.sql and fastwatch.sql. It needs the Edge Function secret GITHUB_DISPATCH_TOKEN (README, Setup).

-- One row a slot: what it asked GitHub for and what came back (kept 60 days by the function).
CREATE TABLE IF NOT EXISTS dispatch_log (
    id          bigserial PRIMARY KEY,
    at          timestamptz NOT NULL DEFAULT now(),
    slot        text,
    command     text,
    ok          boolean,         -- NULL: nothing tried (no token yet)
    http_status integer,
    note        text
);
CREATE INDEX IF NOT EXISTS dispatch_log_at ON dispatch_log (at);
ALTER TABLE dispatch_log ENABLE ROW LEVEL SECURITY;   -- no policies: only the owner and the functions read it
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON dispatch_log FROM anon, authenticated;
        REVOKE ALL ON SEQUENCE dispatch_log_id_seq FROM anon, authenticated;
    END IF;
END $$;

-- The key pg_cron sends and the function checks, made here and kept only in Vault.
DO $$
BEGIN
    IF to_regclass('vault.secrets') IS NOT NULL
       AND NOT EXISTS (SELECT 1 FROM vault.secrets WHERE name = 'dispatch_key') THEN
        PERFORM vault.create_secret(replace(gen_random_uuid()::text || gen_random_uuid()::text, '-', ''),
                                    'dispatch_key', 'dispatcher: pg_cron sends it, the function checks it');
    END IF;
END $$;

-- Every hour at :23 (pg_cron runs on UTC; the function works out the hour in Toronto, so daylight saving needs
-- no change here). The function is deployed with JWT checks off, as it checks the key itself.
DO $$
BEGIN
    IF to_regnamespace('cron') IS NOT NULL AND to_regnamespace('net') IS NOT NULL THEN
        PERFORM cron.schedule('dispatcher', '23 * * * *', $cmd$
            select net.http_post(
                url := 'https://rdzsczqoorpoceajxkdw.supabase.co/functions/v1/dispatcher',
                headers := jsonb_build_object('Content-Type', 'application/json',
                    'x-dispatch-key', (select decrypted_secret from vault.decrypted_secrets
                                       where name = 'dispatch_key')),
                body := '{}'::jsonb, timeout_milliseconds := 30000)
        $cmd$);
    END IF;
END $$;
