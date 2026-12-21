-- The canonical synthetic projection must never be acknowledged without its
-- durable receipt and effect. The migration runner holds the deployment fence.
LOCK TABLE saures_core_dev.outbox, saures_core_dev.consumer_receipt,
 saures_core_dev.runtime_projection IN SHARE ROW EXCLUSIVE MODE;

-- Fail closed rather than inventing receipts or effects for inconsistent history.
DO $guard$
BEGIN
 IF to_regnamespace('saures_inbox_dev') IS NOT NULL THEN
   RAISE EXCEPTION 'Installed Inbox requires a separate Core 8 upgrade';
 END IF;
 IF EXISTS (
   SELECT 1 FROM saures_core_dev.outbox o
   WHERE o.delivery = 'internal' AND o.event_type = 'core.synthetic.projection'
     AND o.state = 'done' AND (o.schema_version <> 1 OR NOT EXISTS (
       SELECT 1 FROM saures_core_dev.consumer_receipt r
       WHERE r.event_id = o.event_id AND r.consumer = 'core-runtime-projection'
     ) OR NOT EXISTS (
       SELECT 1 FROM saures_core_dev.runtime_projection p WHERE p.event_id = o.event_id
     ))
 ) OR EXISTS (
   SELECT 1 FROM saures_core_dev.consumer_receipt r
   JOIN saures_core_dev.outbox o ON o.event_id = r.event_id
   WHERE (r.consumer = 'core-runtime-projection' OR
          (o.delivery = 'internal' AND o.event_type = 'core.synthetic.projection'))
     AND (o.delivery <> 'internal' OR o.event_type <> 'core.synthetic.projection' OR
          o.schema_version <> 1 OR r.consumer <> 'core-runtime-projection' OR NOT EXISTS (
            SELECT 1 FROM saures_core_dev.runtime_projection p WHERE p.event_id = o.event_id
          ))
 ) OR EXISTS (
   SELECT 1 FROM saures_core_dev.runtime_projection p
   JOIN saures_core_dev.outbox o ON o.event_id = p.event_id
   WHERE o.delivery <> 'internal' OR o.event_type <> 'core.synthetic.projection'
      OR o.schema_version <> 1 OR NOT EXISTS (
        SELECT 1 FROM saures_core_dev.consumer_receipt r
        WHERE r.event_id = o.event_id AND r.consumer = 'core-runtime-projection'
      )
 ) THEN
   RAISE EXCEPTION 'Inconsistent synthetic projection history';
 END IF;
END $guard$;

-- Protect both the version-fenced runtime wrapper and the owner-only transition.
-- Other event types, retry/backoff, external reconciliation and lease fencing
-- retain their original semantics.
CREATE OR REPLACE FUNCTION saures_core_dev.finish(event uuid, worker uuid, generation bigint, outcome text)
 RETURNS boolean LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
 IF outcome IS NULL OR outcome NOT IN ('done', 'retry', 'unknown') THEN
   RAISE EXCEPTION 'Invalid delivery outcome';
 END IF;
 UPDATE saures_core_dev.outbox o
 SET state = CASE WHEN outcome = 'retry' AND delivery = 'external' THEN 'unknown'
                  WHEN outcome = 'retry' AND attempts >= 5 THEN 'dead'
                  ELSE outcome END,
     available_at = clock_timestamp() + make_interval(secs => power(2, attempts)),
     lease_owner = NULL, lease_until = NULL
 WHERE o.event_id = event AND o.state = 'leased' AND o.lease_owner = worker
   AND o.lease_generation = generation AND o.lease_until > clock_timestamp()
   AND (outcome <> 'unknown' OR o.delivery = 'external')
   AND (outcome <> 'done' OR o.delivery <> 'internal' OR o.event_type <> 'core.synthetic.projection'
        OR (o.schema_version = 1 AND EXISTS (
          SELECT 1 FROM saures_core_dev.consumer_receipt r
          WHERE r.event_id = o.event_id AND r.consumer = 'core-runtime-projection'
        ) AND EXISTS (
          SELECT 1 FROM saures_core_dev.runtime_projection p WHERE p.event_id = o.event_id
        )));
 RETURN FOUND;
END $$;

CREATE OR REPLACE FUNCTION saures_core_dev.receive(event uuid, worker uuid, generation bigint, handler text)
 RETURNS boolean LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE target_type text; target_version integer;
BEGIN
 SELECT o.event_type, o.schema_version INTO target_type, target_version
 FROM saures_core_dev.outbox o
 WHERE o.event_id = event AND o.delivery = 'internal' AND o.state = 'leased'
   AND o.lease_owner = worker AND o.lease_generation = generation AND o.lease_until > clock_timestamp()
 FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'An active internal lease is required'; END IF;
 IF target_type = 'core.synthetic.projection' AND (
    target_version <> 1 OR handler IS DISTINCT FROM 'core-runtime-projection'
 ) OR (handler = 'core-runtime-projection' AND target_type <> 'core.synthetic.projection') THEN
   RAISE EXCEPTION 'Invalid synthetic projection consumer or contract' USING ERRCODE = '23514';
 END IF;
 INSERT INTO saures_core_dev.consumer_receipt(consumer, event_id) VALUES (handler, event)
 ON CONFLICT DO NOTHING;
 RETURN FOUND;
END $$;

-- Receipt insertion precedes projection in the existing worker transaction.
-- Validate at commit so an isolated receipt cannot poison replay/deduplication.
-- SECURITY DEFINER is necessary: deferred invocation can occur after the
-- runtime wrapper returned, under a role without direct table read access.
CREATE FUNCTION saures_core_dev.require_projection_for_receipt()
 RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
 IF EXISTS (
   SELECT 1 FROM saures_core_dev.outbox o WHERE o.event_id = NEW.event_id
   AND (NEW.consumer = 'core-runtime-projection' OR
        (o.delivery = 'internal' AND o.event_type = 'core.synthetic.projection'))
   AND (o.delivery <> 'internal' OR o.event_type <> 'core.synthetic.projection' OR
        o.schema_version <> 1 OR NEW.consumer <> 'core-runtime-projection' OR NOT EXISTS (
          SELECT 1 FROM saures_core_dev.runtime_projection p WHERE p.event_id = o.event_id
        ))
 ) THEN
   RAISE EXCEPTION 'Synthetic projection receipt requires its projection' USING ERRCODE = '23514';
 END IF;
 RETURN NEW;
END $$;

CREATE CONSTRAINT TRIGGER projection_receipt_integrity
 AFTER INSERT ON saures_core_dev.consumer_receipt
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
 EXECUTE FUNCTION saures_core_dev.require_projection_for_receipt();

REVOKE ALL ON FUNCTION saures_core_dev.finish(uuid,uuid,bigint,text),
 saures_core_dev.receive(uuid,uuid,bigint,text),
 saures_core_dev.require_projection_for_receipt() FROM PUBLIC;
