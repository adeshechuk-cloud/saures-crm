-- Synthetic Auth admission binds to an explicitly initialized physical PostgreSQL timeline.
BEGIN;
SET LOCAL search_path = pg_catalog;
DO $guard$
BEGIN
 IF current_database() <> 'saures_demo'
    OR (SELECT value FROM saures_pilot.meta WHERE key = 'mode') IS DISTINCT FROM 'demo'
    OR pg_is_in_recovery() THEN
   RAISE EXCEPTION 'Synthetic Auth fence requires the local demo primary';
 END IF;
END
$guard$;
CREATE TABLE saures_pilot.pilot_auth_fence (
 singleton boolean PRIMARY KEY CHECK (singleton),
 admitted_timeline text NOT NULL CHECK (admitted_timeline ~ '^[0-9A-F]{8}$'),
 reset_at timestamptz
);
INSERT INTO saures_pilot.pilot_auth_fence(singleton,admitted_timeline)
 SELECT true, CASE WHEN left(pg_walfile_name(pg_current_wal_lsn()),8) = '00000001'
       AND NOT EXISTS (SELECT 1 FROM saures_pilot.pilot_credentials)
       AND NOT EXISTS (SELECT 1 FROM saures_pilot.pilot_partner_credentials)
       AND NOT EXISTS (SELECT 1 FROM saures_pilot.pilot_customer_accounts)
       AND NOT EXISTS (SELECT 1 FROM saures_pilot.pilot_sessions)
       AND NOT EXISTS (SELECT 1 FROM saures_pilot.pilot_partner_sessions)
       AND NOT EXISTS (SELECT 1 FROM saures_pilot.pilot_customer_sessions)
   THEN '00000001' ELSE '00000000' END;
REVOKE ALL ON TABLE saures_pilot.pilot_auth_fence FROM PUBLIC;
CREATE FUNCTION saures_pilot.auth_restore_ready()
 RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $fence$
 SELECT CASE WHEN pg_is_in_recovery() THEN false ELSE EXISTS (
   SELECT 1 FROM saures_pilot.pilot_auth_fence
   WHERE singleton AND admitted_timeline = left(pg_walfile_name(pg_current_wal_lsn()),8)
 ) END;
$fence$;
REVOKE ALL ON FUNCTION saures_pilot.auth_restore_ready() FROM PUBLIC;
COMMIT;
