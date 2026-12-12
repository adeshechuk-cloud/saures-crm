-- Run during a synthetic restore with dispatch disabled, before any runtime connects.
BEGIN;
SET LOCAL search_path = pg_catalog;
SET LOCAL lock_timeout = '15s';
SET LOCAL statement_timeout = '45s';
SELECT pg_advisory_xact_lock(1533124402, 222);
DO $restore$
BEGIN
 IF (
   (current_database() ~ '^saures_core_restore_[a-f0-9]{12}$'
    AND current_user = ('saures_core_owner_' || right(current_database(), 12)))
   OR
   (current_database() = 'saures_demo' AND current_user = 'saures_stage_owner'
    AND session_user = 'saures_stage_admin'
    AND current_setting('saures.closed_stage_restore', true) = 'operator-confirmed'
    AND (SELECT value FROM saures_pilot.meta WHERE key = 'stage_core') = 'isolated-synthetic-v1'
    AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'saures_demo' AND NOT rolcanlogin)
    AND NOT EXISTS (SELECT 1 FROM pg_stat_activity WHERE datname = current_database() AND usename = 'saures_demo'))
 ) IS DISTINCT FROM TRUE
    OR (SELECT value FROM saures_pilot.meta WHERE key = 'mode') IS DISTINCT FROM 'demo' THEN
   RAISE EXCEPTION 'Restore fencing requires a dedicated synthetic restore owned by Core';
 END IF;
 UPDATE saures_core_dev.outbox
 SET state = CASE WHEN delivery = 'external' THEN 'unknown'
                  WHEN attempts >= 5 THEN 'dead' ELSE 'retry' END,
     lease_owner = NULL,
     lease_until = NULL,
     lease_generation = lease_generation + 1
 WHERE state = 'leased' OR (delivery = 'external' AND state IN ('pending', 'retry'));
END
$restore$;
COMMIT;
