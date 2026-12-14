CREATE TABLE saures_core_dev.module_flag_state (
 singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
 version bigint NOT NULL CHECK (version > 0)
);
INSERT INTO saures_core_dev.module_flag_state(singleton, version) VALUES (true, 1);

CREATE TABLE saures_core_dev.module_flags (
 module_id text PRIMARY KEY CHECK (module_id ~ '^[a-z][a-z0-9-]{0,47}$'),
 enabled boolean NOT NULL,
 mutable boolean NOT NULL
);
INSERT INTO saures_core_dev.module_flags(module_id, enabled, mutable) VALUES
 ('database', true, false), ('health', true, true), ('auth', true, true),
 ('outbox-lifecycle', true, false), ('core-diagnostics', true, true);

CREATE TABLE saures_core_dev.module_flag_dependencies (
 module_id text NOT NULL REFERENCES saures_core_dev.module_flags(module_id),
 dependency_id text NOT NULL REFERENCES saures_core_dev.module_flags(module_id),
 required boolean NOT NULL,
 PRIMARY KEY(module_id, dependency_id),
 CHECK(module_id <> dependency_id)
);
INSERT INTO saures_core_dev.module_flag_dependencies(module_id, dependency_id, required) VALUES
 ('health','database',true), ('auth','database',true),
 ('outbox-lifecycle','database',true), ('core-diagnostics','database',true),
 ('core-diagnostics','auth',true), ('core-diagnostics','outbox-lifecycle',true);

CREATE TABLE saures_core_dev.module_flag_audit (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 actor_id bigint NOT NULL,
 module_id text NOT NULL REFERENCES saures_core_dev.module_flags(module_id),
 previous_enabled boolean NOT NULL,
 enabled boolean NOT NULL,
 previous_version bigint NOT NULL,
 version bigint NOT NULL,
 reason text NOT NULL CHECK (length(reason) BETWEEN 1 AND 500),
 correlation_id uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK(version = previous_version + 1)
);

CREATE FUNCTION saures_core_dev.reject_module_flag_audit_mutation()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
 RAISE EXCEPTION 'Module flag audit is append-only';
END $$;
CREATE TRIGGER module_flag_audit_immutable
 BEFORE UPDATE OR DELETE ON saures_core_dev.module_flag_audit
 FOR EACH ROW EXECUTE FUNCTION saures_core_dev.reject_module_flag_audit_mutation();

CREATE FUNCTION saures_core_dev.module_flag_snapshot()
RETURNS TABLE(version bigint, module_id text, enabled boolean, mutable boolean)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
 SELECT s.version, f.module_id, f.enabled, f.mutable
 FROM saures_core_dev.module_flag_state s CROSS JOIN saures_core_dev.module_flags f
 WHERE s.singleton ORDER BY f.module_id
$$;

CREATE FUNCTION saures_core_dev.update_module_flag(
 target text, next_enabled boolean, expected_version bigint, change_reason text,
 actor bigint, session_digest text, request_correlation uuid
) RETURNS TABLE(version bigint, module_id text, enabled boolean, audit_id bigint)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE current_version bigint; previous_enabled boolean; target_mutable boolean;
BEGIN
 IF actor IS NULL OR actor <= 0 OR session_digest IS NULL OR request_correlation IS NULL OR
    change_reason IS NULL OR length(btrim(change_reason)) NOT BETWEEN 1 AND 500 OR
    change_reason ~ '[[:cntrl:]]' THEN
   RAISE EXCEPTION 'Invalid module flag command' USING ERRCODE = '22023';
 END IF;
 IF NOT EXISTS (
   SELECT 1 FROM saures_pilot.pilot_sessions s
   JOIN saures_pilot.users u ON u.id=s.user_id
   WHERE s.digest=session_digest AND s.user_id=actor AND s.expires_at>clock_timestamp()
     AND u.active=1 AND u.role='admin'
 ) THEN
   RAISE EXCEPTION 'Active administrator session required' USING ERRCODE = '42501';
 END IF;
 SELECT s.version INTO current_version FROM saures_core_dev.module_flag_state s
  WHERE s.singleton FOR UPDATE;
 IF current_version IS DISTINCT FROM expected_version THEN
   RAISE EXCEPTION 'Module flag version conflict' USING ERRCODE = '40001';
 END IF;
 SELECT f.enabled, f.mutable INTO previous_enabled, target_mutable
  FROM saures_core_dev.module_flags f WHERE f.module_id=target FOR UPDATE;
 IF NOT FOUND OR NOT target_mutable THEN
   RAISE EXCEPTION 'Module flag unavailable' USING ERRCODE = '22023';
 END IF;
 IF target='auth' AND NOT next_enabled THEN
   RAISE EXCEPTION 'Auth cannot be disabled while protected UI is active' USING ERRCODE = '42501';
 END IF;
 IF NOT next_enabled AND EXISTS (
   SELECT 1 FROM saures_core_dev.module_flag_dependencies d
   JOIN saures_core_dev.module_flags dependent ON dependent.module_id=d.module_id AND dependent.enabled
   WHERE d.dependency_id=target AND d.required
 ) THEN
   RAISE EXCEPTION 'Module has an enabled dependent' USING ERRCODE = '23514';
 END IF;
 IF next_enabled AND EXISTS (
   SELECT 1 FROM saures_core_dev.module_flag_dependencies d
   JOIN saures_core_dev.module_flags dependency ON dependency.module_id=d.dependency_id
   WHERE d.module_id=target AND d.required AND NOT dependency.enabled
 ) THEN
   RAISE EXCEPTION 'Required module dependency is disabled' USING ERRCODE = '23514';
 END IF;
 UPDATE saures_core_dev.module_flags AS f SET enabled=next_enabled WHERE f.module_id=target;
 UPDATE saures_core_dev.module_flag_state SET version=current_version+1 WHERE singleton;
 INSERT INTO saures_core_dev.module_flag_audit
  (actor_id,module_id,previous_enabled,enabled,previous_version,version,reason,correlation_id)
 VALUES(actor,target,previous_enabled,next_enabled,current_version,current_version+1,
        btrim(change_reason),request_correlation) RETURNING id INTO audit_id;
 version := current_version+1; module_id := target; enabled := next_enabled;
 RETURN NEXT;
END $$;

REVOKE ALL ON saures_core_dev.module_flag_state, saures_core_dev.module_flags,
 saures_core_dev.module_flag_dependencies, saures_core_dev.module_flag_audit FROM PUBLIC;
REVOKE ALL ON FUNCTION saures_core_dev.module_flag_snapshot() FROM PUBLIC;
REVOKE ALL ON FUNCTION saures_core_dev.update_module_flag(text,boolean,bigint,text,bigint,text,uuid) FROM PUBLIC;
