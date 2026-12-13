-- Opt-in synthetic Integration Foundation. Reuses the existing Core outbox.
BEGIN;
SET LOCAL search_path = pg_catalog;
DO $guard$
BEGIN
  IF current_database() <> 'saures_demo' OR current_user <> 'saures_demo'
    OR (SELECT value FROM saures_pilot.meta WHERE key='mode') IS DISTINCT FROM 'demo'
    OR pg_is_in_recovery() THEN
    RAISE EXCEPTION 'Inbox Foundation requires the dedicated synthetic database';
  END IF;
  PERFORM saures_core_dev.require_runtime_version(6);
END
$guard$;

CREATE SCHEMA saures_inbox_dev;
REVOKE ALL ON SCHEMA saures_inbox_dev FROM PUBLIC;

CREATE TABLE saures_inbox_dev.connection (
  id text PRIMARY KEY,
  scope text NOT NULL,
  stream text NOT NULL,
  service_role name NOT NULL UNIQUE,
  credential_ref text NOT NULL CHECK (credential_ref ~ '^mock-ref:[a-z0-9-]{1,64}$'),
  version bigint NOT NULL DEFAULT 1 CHECK (version > 0),
  generation bigint NOT NULL DEFAULT 1 CHECK (generation > 0),
  state text NOT NULL DEFAULT 'active' CHECK (state IN ('active','revoked','unknown')),
  admitted_timeline text NOT NULL DEFAULT left(pg_walfile_name(pg_current_wal_lsn()),8)
    CHECK (admitted_timeline ~ '^[A-F0-9]{8}$'),
  UNIQUE (id, stream)
);

CREATE TABLE saures_inbox_dev.cursor_state (
  connection_id text NOT NULL,
  stream text NOT NULL,
  checkpoint text NOT NULL,
  version bigint NOT NULL DEFAULT 1 CHECK (version > 0),
  PRIMARY KEY (connection_id, stream),
  FOREIGN KEY (connection_id, stream) REFERENCES saures_inbox_dev.connection(id, stream)
);

CREATE TABLE saures_inbox_dev.command_receipt (
  connection_id text NOT NULL REFERENCES saures_inbox_dev.connection(id),
  command_id text NOT NULL,
  canonical_hash text NOT NULL CHECK (canonical_hash ~ '^[0-9a-f]{64}$'),
  PRIMARY KEY (connection_id, command_id)
);

CREATE TABLE saures_inbox_dev.inbox (
  connection_id text NOT NULL,
  stream text NOT NULL,
  delivery_id text NOT NULL,
  external_id text NOT NULL,
  external_version bigint NOT NULL CHECK (external_version > 0),
  command_id text NOT NULL,
  canonical_hash text NOT NULL CHECK (canonical_hash ~ '^[0-9a-f]{64}$'),
  event_id uuid NOT NULL UNIQUE REFERENCES saures_core_dev.outbox(event_id),
  received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (connection_id, delivery_id),
  UNIQUE (connection_id, stream, external_id, external_version),
  FOREIGN KEY (connection_id, stream) REFERENCES saures_inbox_dev.connection(id, stream),
  FOREIGN KEY (connection_id, command_id) REFERENCES saures_inbox_dev.command_receipt(connection_id, command_id)
);

CREATE TABLE saures_inbox_dev.reconciliation (
  connection_id text NOT NULL REFERENCES saures_inbox_dev.connection(id),
  generation bigint NOT NULL,
  evidence_sha256 text NOT NULL CHECK (evidence_sha256 ~ '^[a-f0-9]{64}$'),
  confirmed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (connection_id, generation)
);

CREATE FUNCTION saures_inbox_dev.change_connection(
  connection text, expected bigint, operation text, new_reference text, new_identity name, evidence text
) RETURNS text LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE current_binding saures_inbox_dev.connection%ROWTYPE;
DECLARE next_timeline text;
BEGIN
  SELECT * INTO current_binding FROM saures_inbox_dev.connection c
  WHERE c.id=connection FOR UPDATE;
  IF NOT FOUND OR current_binding.version IS DISTINCT FROM expected OR pg_is_in_recovery() THEN
    RETURN 'denied';
  END IF;
  next_timeline := left(pg_walfile_name(pg_current_wal_lsn()),8);
  IF operation IN ('rotate','reconcile') AND (
    new_identity IS NULL OR new_identity=current_binding.service_role
    OR NOT EXISTS (
      SELECT 1 FROM pg_roles r WHERE r.rolname=new_identity
      AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolreplication OR r.rolcreatedb OR r.rolbypassrls)
    ) OR EXISTS (SELECT 1 FROM saures_inbox_dev.connection c WHERE c.service_role=new_identity)
  ) THEN RETURN 'denied'; END IF;
  CASE operation
    WHEN 'revoke' THEN
      UPDATE saures_inbox_dev.connection c
      SET state='revoked', version=version+1, generation=generation+1 WHERE c.id=connection;
    WHEN 'rotate' THEN
      IF current_binding.state <> 'active' OR current_binding.admitted_timeline <> next_timeline
        OR new_reference IS NULL OR new_reference !~ '^mock-ref:[a-z0-9-]{1,64}$'
        OR current_binding.credential_ref = new_reference THEN RETURN 'denied'; END IF;
      UPDATE saures_inbox_dev.connection c
      SET credential_ref=new_reference, service_role=new_identity, version=version+1, generation=generation+1 WHERE c.id=connection;
    WHEN 'quarantine' THEN
      UPDATE saures_inbox_dev.connection c
      SET state='unknown',version=version+1,generation=generation+1 WHERE c.id=connection;
    WHEN 'reconcile' THEN
      IF (current_binding.state='active' AND current_binding.admitted_timeline=next_timeline)
        OR evidence IS NULL OR evidence !~ '^[a-f0-9]{64}$'
        OR new_reference IS NULL OR new_reference !~ '^mock-ref:[a-z0-9-]{1,64}$'
        OR current_binding.credential_ref=new_reference THEN RETURN 'denied'; END IF;
      INSERT INTO saures_inbox_dev.reconciliation(connection_id,generation,evidence_sha256)
        VALUES (connection,current_binding.generation+1,evidence);
      UPDATE saures_inbox_dev.connection c
      SET credential_ref=new_reference, service_role=new_identity, state='active', admitted_timeline=next_timeline,
        version=version+1, generation=generation+1 WHERE c.id=connection;
    ELSE RETURN 'invalid';
  END CASE;
  RETURN 'changed';
END
$$;

CREATE FUNCTION saures_inbox_dev.apply(
  p_connection text, p_scope text, p_generation bigint, p_stream text,
  p_delivery text, p_payload jsonb, p_expected_version bigint, p_checkpoint text,
  p_command text, p_external_id text, p_external_version bigint
) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog
AS $$
DECLARE
  prior_hash text;
  computed_digest text;
  outbox_event uuid;
BEGIN
  IF pg_is_in_recovery() THEN RETURN 'denied'; END IF;
  -- Configuration changes and input use one lock and the actual DB identity.
  PERFORM 1 FROM saures_inbox_dev.connection c
  WHERE c.id=p_connection AND c.scope=p_scope AND c.stream=p_stream
    AND c.generation=p_generation AND c.state='active' AND c.service_role=session_user
    AND c.admitted_timeline=left(pg_walfile_name(pg_current_wal_lsn()),8)
  FOR UPDATE;
  IF NOT FOUND THEN RETURN 'denied'; END IF;

  IF p_delivery IS NULL OR char_length(p_delivery) NOT BETWEEN 1 AND 100
    OR p_payload IS NULL OR jsonb_typeof(p_payload) <> 'object' OR octet_length(p_payload::text) > 16384
    OR p_expected_version IS NULL OR p_expected_version < 1
    OR p_checkpoint IS NULL OR char_length(p_checkpoint) NOT BETWEEN 1 AND 256
    OR p_command IS NULL OR char_length(p_command) NOT BETWEEN 1 AND 100
    OR p_external_id IS NULL OR char_length(p_external_id) NOT BETWEEN 1 AND 100
    OR p_external_version IS NULL OR p_external_version < 1 THEN RETURN 'invalid'; END IF;

  computed_digest := encode(sha256(convert_to(jsonb_build_object(
    'payload',p_payload,'externalId',p_external_id,'externalVersion',p_external_version
  )::text,'UTF8')),'hex');

  SELECT i.canonical_hash INTO prior_hash FROM saures_inbox_dev.inbox i
    WHERE i.connection_id=p_connection AND i.delivery_id=p_delivery;
  IF FOUND THEN
    RETURN CASE WHEN prior_hash=computed_digest THEN 'duplicate' ELSE 'hash_conflict' END;
  END IF;

  SELECT r.canonical_hash INTO prior_hash FROM saures_inbox_dev.command_receipt r
    WHERE r.connection_id=p_connection AND r.command_id=p_command;
  IF FOUND THEN
    RETURN CASE WHEN prior_hash=computed_digest THEN 'command_duplicate' ELSE 'idempotency_conflict' END;
  END IF;

  SELECT i.canonical_hash INTO prior_hash FROM saures_inbox_dev.inbox i
    WHERE i.connection_id=p_connection AND i.stream=p_stream
      AND i.external_id=p_external_id AND i.external_version=p_external_version;
  IF FOUND THEN
    RETURN CASE WHEN prior_hash=computed_digest THEN 'external_duplicate' ELSE 'external_conflict' END;
  END IF;

  PERFORM saures_core_dev.require_runtime_version(6);
  UPDATE saures_inbox_dev.cursor_state
    SET checkpoint=p_checkpoint, version=version+1
    WHERE connection_id=p_connection AND stream=p_stream AND version=p_expected_version;
  IF NOT FOUND THEN RETURN 'stale_cursor'; END IF;

  outbox_event := gen_random_uuid();
  INSERT INTO saures_core_dev.outbox(event_id,event_type,schema_version,aggregate_id,aggregate_version,
                                    correlation_id,payload,delivery)
    VALUES (outbox_event,'core.synthetic.projection',1,outbox_event::text,1,outbox_event,'{}'::jsonb,'internal');
  INSERT INTO saures_inbox_dev.command_receipt(connection_id,command_id,canonical_hash)
    VALUES (p_connection,p_command,computed_digest);
  INSERT INTO saures_inbox_dev.inbox(connection_id,stream,delivery_id,external_id,external_version,
                                    command_id,canonical_hash,event_id)
    VALUES (p_connection,p_stream,p_delivery,p_external_id,p_external_version,p_command,computed_digest,outbox_event);
  RETURN 'applied';
END
$$;

REVOKE ALL ON FUNCTION
  saures_inbox_dev.apply(text,text,bigint,text,text,jsonb,bigint,text,text,text,bigint),
  saures_inbox_dev.change_connection(text,bigint,text,text,name,text)
FROM PUBLIC;
COMMIT;
