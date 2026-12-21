-- Paired with immutable Core 008 by the coordinated synthetic upgrade runner.
DO $paired$
BEGIN
 IF current_database()<>'saures_demo' OR current_user<>'saures_demo' OR session_user<>'saures_demo'
    OR pg_is_in_recovery() OR (SELECT value FROM saures_pilot.meta WHERE key='mode') IS DISTINCT FROM 'demo'
    OR EXISTS (SELECT 1 FROM saures_pilot.meta WHERE key='stage_core')
    OR to_regclass('pg_temp.inbox_upgrade_identity') IS NULL
    OR NOT EXISTS (SELECT 1 FROM pg_locks WHERE locktype='advisory' AND pid=pg_backend_pid()
       AND classid=1533124402::oid AND objid=222::oid AND objsubid=2 AND mode='ExclusiveLock' AND granted)
    OR NOT EXISTS (SELECT 1 FROM saures_core_dev.migration_history WHERE version=8
       AND filename='008_projection_invariant.sql'
       AND sha256='edf5f3090bc40b956ac86ad6433fd2ee511b95e32ac257bca4cdfda0237c0ddf') THEN
   RAISE EXCEPTION 'Inbox 002 requires the paired Core 8 transaction';
 END IF;
END $paired$;

CREATE OR REPLACE FUNCTION saures_inbox_dev.apply(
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

  PERFORM saures_core_dev.require_runtime_version(8);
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

CREATE TABLE saures_inbox_dev.core8_upgrade_history (
 version integer PRIMARY KEY CHECK (version = 2),
 filename text NOT NULL,
 sha256 text NOT NULL CHECK (sha256 ~ '^[a-f0-9]{64}$'),
 inbox_001_sha256 text NOT NULL CHECK (inbox_001_sha256 ~ '^[a-f0-9]{64}$'),
 core_008_sha256 text NOT NULL CHECK (core_008_sha256 ~ '^[a-f0-9]{64}$'),
 applied_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON saures_inbox_dev.core8_upgrade_history FROM PUBLIC;
