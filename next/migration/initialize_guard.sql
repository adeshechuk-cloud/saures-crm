-- Synthetic initialization only. psql holds one transaction through the entire import.
BEGIN;
SET LOCAL lock_timeout = '10s';
SELECT pg_catalog.pg_advisory_xact_lock(1533124402, 222);
DO $guard$
BEGIN
 IF current_database() <> 'saures_demo' OR current_user <> 'saures_demo' THEN
   RAISE EXCEPTION 'Synthetic initialization requires the dedicated demo database';
 END IF;
 IF EXISTS (SELECT 1 FROM pg_catalog.pg_namespace WHERE nspname = 'saures_pilot') THEN
   RAISE EXCEPTION 'The synthetic schema has already been initialized';
 END IF;
END
$guard$;
COMMIT;
