-- The database user our agent's queries run as. It can look but not change anything.
-- Postgres enforces this itself, so a clever query can't get around it.
-- Safe to run more than once.
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_readonly') THEN
        CREATE ROLE agent_readonly LOGIN CONNECTION LIMIT 5;   -- no password: only usable inside the db container
    END IF;
END $$;

GRANT SELECT ON ALL TABLES IN SCHEMA public TO agent_readonly;
GRANT pg_read_all_stats TO agent_readonly;                     -- lets it see what other sessions are doing
ALTER ROLE agent_readonly SET default_transaction_read_only = on;
ALTER ROLE agent_readonly SET statement_timeout = '5s';
