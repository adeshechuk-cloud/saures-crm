-- Operators issue permits. Only the independently provisioned local CLI executor consumes them.
BEGIN;
SET LOCAL search_path = pg_catalog;
DO $guard$
BEGIN
 IF current_database() <> 'saures_demo'
    OR (SELECT value FROM saures_pilot.meta WHERE key='mode') IS DISTINCT FROM 'demo'
    OR to_regclass('saures_pilot.pilot_break_glass_grants') IS NULL THEN
   RAISE EXCEPTION 'Break Glass executor requires the dedicated synthetic Auth fixture';
 END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='saures_auth_recovery_executor') THEN
   CREATE ROLE saures_auth_recovery_executor NOLOGIN NOINHERIT;
 END IF;
 IF EXISTS (
   SELECT 1 FROM pg_roles WHERE rolname='saures_auth_recovery_executor'
     AND (rolcanlogin OR rolsuper OR rolreplication OR rolcreaterole OR rolcreatedb OR rolbypassrls)
 ) THEN RAISE EXCEPTION 'Break Glass executor role configuration is unsafe'; END IF;
END
$guard$;

ALTER TABLE saures_pilot.pilot_auth_fence ADD COLUMN break_glass_closed_at timestamptz;
CREATE OR REPLACE FUNCTION saures_pilot.break_glass_context(group_name name)
 RETURNS timestamptz LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $context$
DECLARE restored_at timestamptz;
DECLARE recovery_closed_at timestamptz;
BEGIN
 IF current_database() <> 'saures_demo'
    OR inet_client_addr() IS NOT NULL
    OR (SELECT value FROM saures_pilot.meta WHERE key='mode') IS DISTINCT FROM 'demo'
    OR session_user IN ('saures_demo','saures_auth_recovery_reviewer','saures_auth_recovery_operator')
    OR NOT EXISTS (
      SELECT 1 FROM pg_auth_members m JOIN pg_roles g ON g.oid=m.roleid
      JOIN pg_roles a ON a.oid=m.member WHERE g.rolname=group_name AND a.rolname=session_user
    )
    OR (
      (SELECT value FROM saures_pilot.meta WHERE key='stage_core') = 'demo'
      AND (EXISTS (SELECT 1 FROM pg_roles WHERE rolname='saures_demo' AND rolcanlogin)
           OR EXISTS (SELECT 1 FROM pg_stat_activity WHERE datname=current_database() AND usename='saures_demo'))
    ) THEN
   RAISE LOG 'Break Glass access rejected actor=%', session_user;
   RAISE EXCEPTION 'Break Glass operator access denied';
 END IF;
 PERFORM pg_advisory_xact_lock(1533124402, 305);
 SELECT reset_at, break_glass_closed_at INTO restored_at, recovery_closed_at FROM saures_pilot.pilot_auth_fence WHERE singleton FOR UPDATE;
 IF restored_at IS NULL OR restored_at < clock_timestamp() - interval '2 hours'
    OR saures_pilot.auth_restore_ready() IS DISTINCT FROM true THEN
   RAISE LOG 'Break Glass fence rejected actor=%', session_user;
   RAISE EXCEPTION 'Break Glass requires completed current restore fencing';
 END IF;
 IF recovery_closed_at >= restored_at OR EXISTS (SELECT 1 FROM saures_pilot.users WHERE active=1) THEN
   RAISE LOG 'Break Glass already closed actor=%', session_user;
   RAISE EXCEPTION 'Break Glass is closed';
 END IF;
 RETURN restored_at;
END
$context$;

CREATE OR REPLACE FUNCTION saures_pilot.consume_break_glass(
 grant_id uuid, grant_digest text, login text, password_digest text, factor_key text,
 encrypted_factor text, last_step bigint, recovery_digests text[]
) RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $consume$
DECLARE restored_at timestamptz;
DECLARE target bigint;
DECLARE current_step bigint;
BEGIN
 restored_at := saures_pilot.break_glass_context('saures_auth_recovery_executor');
 SELECT g.user_id INTO target FROM saures_pilot.pilot_break_glass_grants g
  JOIN saures_pilot.pilot_break_glass_reviews r USING (reset_at,user_id)
  WHERE g.id=grant_id AND g.grant_digest=consume_break_glass.grant_digest
    AND g.issuer<>session_user AND g.reset_at=restored_at AND g.consumed_at IS NULL
    AND g.expires_at>clock_timestamp() AND r.reviewer<>g.issuer AND r.reviewer<>session_user
    AND EXISTS (
      SELECT 1 FROM pg_auth_members m JOIN pg_roles role_group ON role_group.oid=m.roleid
      JOIN pg_roles actor ON actor.oid=m.member
      WHERE role_group.rolname='saures_auth_recovery_operator' AND actor.rolname=g.issuer
    )
    AND NOT EXISTS (
      SELECT 1 FROM pg_auth_members m JOIN pg_roles role_group ON role_group.oid=m.roleid
      JOIN pg_roles actor ON actor.oid=m.member
      WHERE role_group.rolname IN ('saures_auth_recovery_operator','saures_auth_recovery_reviewer')
        AND actor.rolname=session_user
    )
  FOR UPDATE OF g;
 IF target IS NULL THEN
   RAISE LOG 'Break Glass permit rejected actor=%', session_user;
   RAISE EXCEPTION 'Break Glass permit is invalid or expired';
 END IF;
 current_step := floor(extract(epoch FROM clock_timestamp()) / 30)::bigint;
 IF login IS NULL OR login !~ '^[a-z0-9._-]{3,48}$'
    OR password_digest IS NULL OR password_digest !~ '^[a-f0-9]{32}:[a-f0-9]{128}$'
    OR factor_key IS NULL OR factor_key !~ '^[A-Za-z0-9_-]{1,32}$'
    OR encrypted_factor IS NULL OR encrypted_factor !~ '^v2[.][A-Za-z0-9_-]{80}[.][A-Za-z0-9_-]{64}$'
    OR last_step IS NULL OR last_step NOT BETWEEN current_step-1 AND current_step+1
    OR recovery_digests IS NULL OR cardinality(recovery_digests) <> 8
    OR (SELECT count(DISTINCT digest) FROM unnest(recovery_digests) digest WHERE digest ~ '^[a-f0-9]{64}$') <> 8 THEN
   RAISE LOG 'Break Glass credentials rejected actor=%', session_user;
   RAISE EXCEPTION 'Break Glass requires new password, confirmed MFA and eight recovery codes';
 END IF;
 UPDATE saures_pilot.users SET active=1 WHERE id=target AND role='admin' AND active=0;
 IF NOT FOUND THEN RAISE EXCEPTION 'Break Glass requires a reconciled disabled administrator'; END IF;
 INSERT INTO saures_pilot.pilot_credentials(user_id,login,digest)
 VALUES (target,login,password_digest);
 INSERT INTO saures_pilot.pilot_auth_factors(user_id,key_version,encrypted_factor,last_step)
 VALUES (target,factor_key,encrypted_factor,last_step);
 INSERT INTO saures_pilot.pilot_auth_recovery(user_id,digest)
 SELECT target,digest FROM unnest(recovery_digests) digest;
 UPDATE saures_pilot.pilot_break_glass_grants SET consumed_at=clock_timestamp() WHERE id=grant_id;
 UPDATE saures_pilot.pilot_auth_fence SET break_glass_closed_at=clock_timestamp() WHERE singleton;
 INSERT INTO saures_pilot.pilot_break_glass_audit(actor,action,user_id,grant_id,reset_at)
 VALUES (session_user,'consume',target,grant_id,restored_at);
 RETURN target;
END
$consume$;

REVOKE ALL ON FUNCTION saures_pilot.consume_break_glass(uuid,text,text,text,text,text,bigint,text[])
 FROM PUBLIC,saures_auth_recovery_operator,saures_auth_recovery_reviewer;
REVOKE ALL ON TABLE saures_pilot.pilot_break_glass_reviews,
 saures_pilot.pilot_break_glass_grants,saures_pilot.pilot_break_glass_audit
 FROM PUBLIC,saures_auth_recovery_operator,saures_auth_recovery_reviewer,saures_auth_recovery_executor;
GRANT USAGE ON SCHEMA saures_pilot TO saures_auth_recovery_executor;
GRANT EXECUTE ON FUNCTION saures_pilot.consume_break_glass(uuid,text,text,text,text,text,bigint,text[])
 TO saures_auth_recovery_executor;
COMMIT;
