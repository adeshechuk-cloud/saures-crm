-- Private synthetic owner. No domain app tables or worker consumers are referenced.
CREATE SCHEMA saures_transfer_dev;
REVOKE ALL ON SCHEMA saures_transfer_dev FROM PUBLIC;

CREATE TABLE saures_transfer_dev.employee (
  id text PRIMARY KEY, scope text NOT NULL, active boolean NOT NULL
);
CREATE TABLE saures_transfer_dev.authority (
  actor text NOT NULL, scope text NOT NULL, active boolean NOT NULL,
  PRIMARY KEY (actor, scope)
);
CREATE TABLE saures_transfer_dev.task (
  id text PRIMARY KEY, scope text NOT NULL, version integer NOT NULL CHECK (version > 0),
  owner_id text NOT NULL REFERENCES saures_transfer_dev.employee(id),
  author text NOT NULL, closed boolean NOT NULL DEFAULT false
);
CREATE TABLE saures_transfer_dev.preview (
  id uuid PRIMARY KEY, scope text NOT NULL, actor text NOT NULL,
  from_employee text NOT NULL REFERENCES saures_transfer_dev.employee(id),
  to_employee text NOT NULL REFERENCES saures_transfer_dev.employee(id),
  composition jsonb NOT NULL CHECK (jsonb_typeof(composition) = 'object' AND composition <> '{}'),
  CHECK (from_employee <> to_employee)
);
CREATE TABLE saures_transfer_dev.receipt (
  scope text NOT NULL, actor text NOT NULL, key text NOT NULL,
  preview_id uuid NOT NULL REFERENCES saures_transfer_dev.preview(id),
  count integer NOT NULL CHECK (count > 0),
  fingerprint text CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
  PRIMARY KEY (scope, actor, key)
);
CREATE TABLE saures_transfer_dev.audit (
  preview_id uuid PRIMARY KEY REFERENCES saures_transfer_dev.preview(id),
  event_id uuid NOT NULL UNIQUE REFERENCES saures_core_dev.outbox(event_id),
  actor text NOT NULL, count integer NOT NULL CHECK (count > 0),
  correlation_id uuid NOT NULL
);

CREATE FUNCTION saures_transfer_dev.apply_transfer(
  p_preview uuid, p_actor text, p_scope text, p_composition jsonb, p_key text, p_event uuid
) RETURNS text
LANGUAGE plpgsql SET search_path = pg_catalog
AS $$
DECLARE
  plan saures_transfer_dev.preview%ROWTYPE;
  previous saures_transfer_dev.receipt%ROWTYPE;
  expected integer;
  visible integer;
BEGIN
  IF p_key IS NULL OR p_key !~ '^[A-Za-z0-9_-]{1,80}$' OR p_event IS NULL THEN
    RETURN 'invalid';
  END IF;
  PERFORM 1 FROM saures_transfer_dev.authority
    WHERE actor = p_actor AND scope = p_scope AND active FOR SHARE;
  IF NOT FOUND THEN RETURN 'denied'; END IF;

  SELECT * INTO plan FROM saures_transfer_dev.preview
    WHERE id = p_preview AND scope = p_scope AND actor = p_actor FOR SHARE;
  IF NOT FOUND OR plan.composition IS DISTINCT FROM p_composition THEN RETURN 'preview_mismatch'; END IF;

  SELECT count(*) INTO visible FROM (
    SELECT id FROM saures_transfer_dev.employee
    WHERE id IN (plan.from_employee, plan.to_employee) AND scope = p_scope AND active
    ORDER BY id FOR SHARE
  ) AS active_employee;
  IF visible <> 2 THEN RETURN 'denied'; END IF;

  PERFORM pg_advisory_xact_lock(hashtextextended(
    jsonb_build_array('saures_transfer_dev', p_scope, p_actor, p_key)::text, 0
  ));
  SELECT * INTO previous FROM saures_transfer_dev.receipt
    WHERE scope = p_scope AND actor = p_actor AND key = p_key;
  IF FOUND THEN
    RETURN CASE WHEN previous.preview_id = p_preview
      THEN format('applied:%s', previous.count) ELSE 'key_conflict' END;
  END IF;

  SELECT count(*) INTO expected FROM jsonb_each_text(plan.composition);
  -- A scoped, deterministic row lock makes later versions visible to waiting transactions.
  SELECT count(*) INTO visible FROM (
    SELECT task.id FROM saures_transfer_dev.task AS task
    JOIN jsonb_each_text(plan.composition) AS item ON item.key = task.id
    WHERE task.scope = p_scope AND task.owner_id = plan.from_employee AND NOT task.closed
      AND task.version::text = item.value
    ORDER BY task.id FOR UPDATE OF task
  ) AS movable;
  IF expected <> visible THEN RETURN 'version_conflict'; END IF;

  UPDATE saures_transfer_dev.task SET owner_id = plan.to_employee, version = version + 1
    WHERE scope = p_scope AND id IN (SELECT key FROM jsonb_each_text(plan.composition));
  INSERT INTO saures_core_dev.outbox
    (event_id, event_type, schema_version, aggregate_id, aggregate_version, correlation_id, payload, delivery)
    VALUES (p_event, 'organization.transfer.completed', 1, p_preview::text, 1, p_preview,
            jsonb_build_object('scope', p_scope, 'domain', 'tasks', 'count', expected), 'internal');
  INSERT INTO saures_transfer_dev.audit (preview_id,event_id,actor,count,correlation_id)
    VALUES (p_preview, p_event, p_actor, expected, p_preview);
  INSERT INTO saures_transfer_dev.receipt (scope,actor,key,preview_id,count)
    VALUES (p_scope, p_actor, p_key, p_preview, expected);
  RETURN format('applied:%s', expected);
END $$;
REVOKE ALL ON FUNCTION saures_transfer_dev.apply_transfer(uuid,text,text,jsonb,text,uuid) FROM PUBLIC;
