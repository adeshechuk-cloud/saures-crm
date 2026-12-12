-- Durable synthetic pilot staff authentication throttling.
BEGIN;
DO $$ BEGIN
    IF current_database() <> 'saures_demo' OR
        (SELECT value FROM saures_pilot.meta WHERE key='mode') IS DISTINCT FROM 'demo'
    THEN RAISE EXCEPTION 'Pilot Auth throttling requires the demo database'; END IF;
END $$;
CREATE TABLE saures_pilot.pilot_auth_rate_limits (
    bucket text PRIMARY KEY CHECK (bucket ~ '^[0-9a-f]{64}$'),
    window_started timestamptz NOT NULL,
    attempts integer NOT NULL CHECK (attempts BETWEEN 1 AND 120)
);
CREATE INDEX pilot_auth_rate_expiry ON saures_pilot.pilot_auth_rate_limits (window_started);
COMMIT;
