#!/bin/sh
set -eu
# The official entrypoint runs this once for a fresh synthetic volume.
export STAGE_RUNTIME_PASSWORD="$(cat /run/secrets/db_runtime)"
export STAGE_MIGRATOR_PASSWORD="$(cat /run/secrets/db_migrator)"
export STAGE_BACKUP_PASSWORD="$(cat /run/secrets/db_backup)"
psql -X -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname saures_demo <<'SQL'
\getenv runtime_password STAGE_RUNTIME_PASSWORD
\getenv migrator_password STAGE_MIGRATOR_PASSWORD
\getenv backup_password STAGE_BACKUP_PASSWORD
BEGIN;
CREATE ROLE saures_stage_owner NOLOGIN;
CREATE ROLE saures_stage_migrator LOGIN NOINHERIT PASSWORD :'migrator_password';
CREATE ROLE saures_stage_backup LOGIN REPLICATION PASSWORD :'backup_password';
CREATE ROLE saures_demo NOLOGIN;
REVOKE ALL ON DATABASE saures_demo FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT CREATE, CONNECT ON DATABASE saures_demo TO saures_stage_owner;
GRANT CONNECT ON DATABASE saures_demo TO saures_stage_migrator, saures_stage_backup, saures_demo;
GRANT saures_stage_owner TO saures_stage_migrator;
GRANT CREATE, TEMPORARY ON DATABASE saures_demo TO saures_demo;
SET LOCAL ROLE saures_demo;
\i /opt/saures/demo.sql
RESET ROLE;
INSERT INTO saures_pilot.meta (key, value) VALUES ('stage_core', 'demo');
REASSIGN OWNED BY saures_demo TO saures_stage_owner;
REVOKE CREATE, TEMPORARY ON DATABASE saures_demo FROM saures_demo;

SET LOCAL ROLE saures_stage_owner;
REVOKE ALL ON SCHEMA saures_pilot FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA saures_pilot FROM PUBLIC;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA saures_pilot FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA saures_pilot FROM PUBLIC;
ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
GRANT USAGE ON SCHEMA saures_pilot TO saures_demo;
GRANT SELECT ON ALL TABLES IN SCHEMA saures_pilot TO saures_demo;
REVOKE ALL ON saures_pilot.pilot_auth_fence FROM saures_demo;
GRANT EXECUTE ON FUNCTION saures_pilot.auth_restore_ready() TO saures_demo;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA saures_pilot TO saures_demo;
DO $grants$
DECLARE entry record;
BEGIN
 FOR entry IN SELECT tablename FROM pg_catalog.pg_tables
 WHERE schemaname = 'saures_pilot' AND tablename NOT IN ('meta', 'users', 'pilot_audit', 'pilot_auth_fence')
 LOOP
  EXECUTE format('GRANT INSERT, UPDATE, DELETE ON saures_pilot.%I TO saures_demo', entry.tablename);
 END LOOP;
END
$grants$;
GRANT INSERT ON saures_pilot.pilot_audit TO saures_demo;
GRANT UPDATE (active) ON saures_pilot.users TO saures_demo;
RESET ROLE;
ALTER ROLE saures_demo LOGIN PASSWORD :'runtime_password';
COMMIT;
SQL
# Physical replication is a separate pg_hba database selector. The image's
# generic "host all" rule never matches it.
printf '%s\n' 'host replication saures_stage_backup 172.30.241.0/24 scram-sha-256' >> "$PGDATA/pg_hba.conf"
