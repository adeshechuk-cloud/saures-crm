-- Apply once to a synthetic pilot already upgraded with update 007.
BEGIN;
SET LOCAL search_path TO pg_catalog;
SET LOCAL lock_timeout TO '5s';
DO $$ BEGIN
 IF current_database() <> 'saures_demo' OR current_user <> 'saures_demo'
    OR (SELECT value FROM saures_pilot.meta WHERE key='mode') IS DISTINCT FROM 'demo'
    OR to_regclass('saures_pilot.call_audio') IS NULL
    OR NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='saures_pilot'
                  AND table_name='pilot_customer_accounts' AND column_name='legacy_account_id') THEN
   RAISE EXCEPTION 'Synthetic pilot database with update 007 required';
 END IF;
END $$;

CREATE TABLE saures_pilot.pilot_speechkit_jobs (
 call_id bigint PRIMARY KEY REFERENCES saures_pilot.calls(id),
 audio_sha256 text NOT NULL CHECK(audio_sha256 ~ '^[0-9a-f]{64}$'),
 audio_mime text NOT NULL CHECK(audio_mime IN ('audio/wav','audio/mpeg')),
 audio_bytes bigint NOT NULL CHECK(audio_bytes BETWEEN 1 AND 15728640),
 call_duration bigint NOT NULL CHECK(call_duration BETWEEN 1 AND 1800),
 call_revision bigint NOT NULL CHECK(call_revision>=0),
 owner_id bigint NOT NULL REFERENCES saures_pilot.users(id),
 client_id bigint REFERENCES saures_pilot.clients(id),
 requested_by bigint NOT NULL REFERENCES saures_pilot.users(id),
 requested_at timestamptz NOT NULL DEFAULT now(),
 status text NOT NULL CHECK(status='awaiting_provider')
);
COMMIT;
