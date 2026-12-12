-- Run only on the isolated restored synthetic primary with the API and transport stopped.
BEGIN;
SET LOCAL search_path = pg_catalog;
SET LOCAL lock_timeout = '15s';
SET LOCAL statement_timeout = '45s';
DO $restore$
DECLARE prior_timeline text;
DECLARE restored_timeline text;
BEGIN
 IF current_database() <> 'saures_demo'
    OR (SELECT value FROM saures_pilot.meta WHERE key = 'mode') IS DISTINCT FROM 'demo'
    OR current_setting('saures.auth_restore', true) IS DISTINCT FROM 'operator-confirmed'
    OR pg_is_in_recovery()
    OR (
      (SELECT value FROM saures_pilot.meta WHERE key = 'stage_core') = 'demo'
      AND (session_user <> 'saures_stage_admin' OR current_user <> 'saures_stage_owner'
           OR EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'saures_demo' AND rolcanlogin)
           OR EXISTS (SELECT 1 FROM pg_stat_activity WHERE datname = current_database() AND usename = 'saures_demo'))
    ) THEN
   RAISE EXCEPTION 'Auth quarantine requires the isolated synthetic restored primary';
 END IF;
 SELECT admitted_timeline INTO STRICT prior_timeline FROM saures_pilot.pilot_auth_fence
 WHERE singleton FOR UPDATE;
 restored_timeline := left(pg_walfile_name(pg_current_wal_lsn()),8);
 IF restored_timeline = '00000001' OR restored_timeline = prior_timeline THEN
   RAISE EXCEPTION 'Auth quarantine requires a newly promoted timeline';
 END IF;
 -- Remove all restored authentication proofs before admitting this timeline.
 DELETE FROM saures_pilot.pilot_sessions;
 DELETE FROM saures_pilot.pilot_partner_sessions;
 DELETE FROM saures_pilot.pilot_customer_sessions;
 IF to_regclass('saures_pilot.pilot_auth_challenges') IS NOT NULL THEN
   DELETE FROM saures_pilot.pilot_auth_challenges;
   DELETE FROM saures_pilot.pilot_auth_recovery;
   DELETE FROM saures_pilot.pilot_auth_factors;
 END IF;
 DELETE FROM saures_pilot.pilot_credentials;
 DELETE FROM saures_pilot.pilot_partner_credentials;
 -- Preserve account identities, role history and business relations while login stays closed.
 UPDATE saures_pilot.users SET active = 0 WHERE active <> 0;
 UPDATE saures_pilot.partner_users SET active = 0 WHERE active <> 0;
 UPDATE saures_pilot.pilot_customer_accounts SET active = 0, digest = 'disabled-after-pitr';
 UPDATE saures_pilot.pilot_auth_fence SET admitted_timeline = restored_timeline, reset_at = clock_timestamp()
 WHERE singleton;
END
$restore$;
COMMIT;
