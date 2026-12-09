-- Apply once to a synthetic pilot already upgraded with update 003.
BEGIN;
SET LOCAL search_path TO pg_catalog;
SET LOCAL lock_timeout TO '5s';
DO $$ BEGIN
 IF current_database() <> 'saures_demo' OR current_user <> 'saures_demo'
    OR (SELECT value FROM saures_pilot.meta WHERE key='mode') IS DISTINCT FROM 'demo'
    OR to_regclass('saures_pilot.local_dealer_prices') IS NULL THEN
   RAISE EXCEPTION 'Synthetic pilot database with update 003 required';
 END IF;
END $$;
CREATE TABLE saures_pilot.call_audio (
 call_id bigint PRIMARY KEY REFERENCES saures_pilot.calls(id),
 mime text NOT NULL CHECK(mime IN ('audio/wav','audio/mpeg','audio/ogg','audio/flac','audio/mp4')),
 sha256 text NOT NULL,
 content bytea NOT NULL CHECK(octet_length(content) BETWEEN 1 AND 15728640),
 CHECK(sha256=encode(pg_catalog.sha256(content),'hex'))
);
COMMIT;
