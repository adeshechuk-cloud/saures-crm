-- Test schema only. The function reads the existing pilot identities and sessions.
CREATE SCHEMA saures_administration_dev;
REVOKE ALL ON SCHEMA saures_administration_dev FROM PUBLIC;

CREATE TABLE saures_administration_dev.settings (
  scope text PRIMARY KEY CHECK (scope = 'synthetic'),
  version bigint NOT NULL CHECK (version > 0),
  maintenance boolean NOT NULL,
  synthetic_audit_dashboard boolean NOT NULL
);
INSERT INTO saures_administration_dev.settings VALUES ('synthetic', 1, false, false);

CREATE TABLE saures_administration_dev.history (
  scope text NOT NULL REFERENCES saures_administration_dev.settings(scope),
  version bigint NOT NULL,
  maintenance boolean NOT NULL,
  synthetic_audit_dashboard boolean NOT NULL,
  PRIMARY KEY (scope, version)
);
INSERT INTO saures_administration_dev.history
  SELECT * FROM saures_administration_dev.settings;

CREATE TABLE saures_administration_dev.audit (
  scope text NOT NULL,
  version bigint NOT NULL,
  actor_id bigint NOT NULL REFERENCES saures_pilot.users(id),
  correlation_id text NOT NULL CHECK (char_length(correlation_id) BETWEEN 1 AND 100),
  setting text NOT NULL CHECK (setting IN ('maintenance', 'syntheticAuditDashboard')),
  previous_version bigint NOT NULL,
  value boolean NOT NULL,
  PRIMARY KEY (scope, version),
  FOREIGN KEY (scope, version) REFERENCES saures_administration_dev.history(scope, version),
  FOREIGN KEY (scope, previous_version) REFERENCES saures_administration_dev.history(scope, version),
  CHECK (previous_version + 1 = version)
);

CREATE FUNCTION saures_administration_dev.change_setting(
  p_scope text, p_actor_id bigint, p_digest text, p_expected_version bigint,
  p_setting text, p_value boolean, p_correlation_id text
) RETURNS text
LANGUAGE plpgsql SET search_path = pg_catalog
AS $$
DECLARE
  changed saures_administration_dev.settings%ROWTYPE;
BEGIN
  IF p_scope IS DISTINCT FROM 'synthetic' THEN
    RETURN 'denied';
  END IF;

  -- Lock identity before the existing session, so role updates and session
  -- deletion cannot commit while this operation proceeds using the old values.
  PERFORM 1 FROM saures_pilot.users
    WHERE id = p_actor_id AND active = 1 AND role = 'admin'
    FOR UPDATE;
  IF NOT FOUND THEN
    RETURN 'denied';
  END IF;
  PERFORM 1 FROM saures_pilot.pilot_sessions
    WHERE digest = p_digest AND user_id = p_actor_id AND expires_at > clock_timestamp()
    FOR UPDATE;
  IF NOT FOUND THEN
    RETURN 'denied';
  END IF;

  IF p_expected_version IS NULL OR p_expected_version < 1 OR p_expected_version = 9223372036854775807
    OR p_setting IS NULL OR p_setting NOT IN ('maintenance', 'syntheticAuditDashboard')
    OR p_value IS NULL OR p_correlation_id IS NULL OR char_length(p_correlation_id) NOT BETWEEN 1 AND 100 THEN
    RETURN 'invalid';
  END IF;

  UPDATE saures_administration_dev.settings
    SET version = version + 1,
        maintenance = CASE WHEN p_setting = 'maintenance' THEN p_value ELSE maintenance END,
        synthetic_audit_dashboard = CASE WHEN p_setting = 'syntheticAuditDashboard'
          THEN p_value ELSE synthetic_audit_dashboard END
    WHERE scope = p_scope AND version = p_expected_version
    RETURNING * INTO changed;
  IF NOT FOUND THEN
    RETURN 'conflict';
  END IF;

  INSERT INTO saures_administration_dev.history VALUES
    (changed.scope, changed.version, changed.maintenance, changed.synthetic_audit_dashboard);
  INSERT INTO saures_administration_dev.audit VALUES
    (changed.scope, changed.version, p_actor_id, p_correlation_id, p_setting, p_expected_version, p_value);
  RETURN 'applied';
END
$$;
REVOKE ALL ON FUNCTION saures_administration_dev.change_setting(text,bigint,text,bigint,text,boolean,text) FROM PUBLIC;
