-- Workers must resolve external UNKNOWN through reconciliation outside this prototype.
CREATE FUNCTION saures_core_dev.claim(worker uuid, internal_only boolean DEFAULT false)
 RETURNS SETOF saures_core_dev.outbox LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
 IF worker IS NULL OR internal_only IS NULL THEN RAISE EXCEPTION 'Worker identity and delivery scope required'; END IF;
 RETURN QUERY
 WITH expired AS (
   SELECT event_id FROM saures_core_dev.outbox
   WHERE state = 'leased' AND lease_until <= clock_timestamp()
   ORDER BY lease_until, event_id LIMIT 100 FOR UPDATE SKIP LOCKED
 ), recovered AS (
   UPDATE saures_core_dev.outbox e
   SET state = CASE WHEN delivery = 'external' THEN 'unknown'
                    WHEN attempts >= 5 THEN 'dead' ELSE 'retry' END,
       available_at = clock_timestamp() + make_interval(secs => power(2, attempts)),
       lease_owner = NULL, lease_until = NULL
   FROM expired WHERE e.event_id = expired.event_id RETURNING e.event_id
 ), candidate AS (
   SELECT event_id FROM saures_core_dev.outbox
   WHERE state IN ('pending', 'retry') AND available_at <= clock_timestamp()
     AND (NOT internal_only OR delivery = 'internal')
   ORDER BY available_at, event_id LIMIT 1 FOR UPDATE SKIP LOCKED
 )
 UPDATE saures_core_dev.outbox e
 SET state = 'leased', lease_owner = worker, lease_until = clock_timestamp() + interval '30 seconds',
     lease_generation = lease_generation + 1, attempts = attempts + 1
 FROM candidate WHERE e.event_id = candidate.event_id RETURNING e.*;
END $$;

CREATE FUNCTION saures_core_dev.finish(event uuid, worker uuid, generation bigint, outcome text)
 RETURNS boolean LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
 IF outcome IS NULL OR outcome NOT IN ('done', 'retry', 'unknown') THEN
   RAISE EXCEPTION 'Invalid delivery outcome';
 END IF;
 UPDATE saures_core_dev.outbox
 SET state = CASE WHEN outcome = 'retry' AND delivery = 'external' THEN 'unknown'
                  WHEN outcome = 'retry' AND attempts >= 5 THEN 'dead'
                  ELSE outcome END,
     available_at = clock_timestamp() + make_interval(secs => power(2, attempts)),
     lease_owner = NULL, lease_until = NULL
 WHERE event_id = event AND state = 'leased' AND lease_owner = worker
   AND lease_generation = generation AND lease_until > clock_timestamp()
   AND (outcome <> 'unknown' OR delivery = 'external');
 RETURN FOUND;
END $$;

-- Run receipt insertion and its internal business effect in the same transaction.
CREATE FUNCTION saures_core_dev.receive(event uuid, worker uuid, generation bigint, handler text)
 RETURNS boolean LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
 PERFORM 1 FROM saures_core_dev.outbox
 WHERE event_id = event AND delivery = 'internal' AND state = 'leased'
   AND lease_owner = worker AND lease_generation = generation AND lease_until > clock_timestamp()
 FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'An active internal lease is required'; END IF;
 INSERT INTO saures_core_dev.consumer_receipt(consumer, event_id) VALUES (handler, event)
 ON CONFLICT DO NOTHING;
 RETURN FOUND;
END $$;

-- Only the isolated Core operator may replay an internal terminal event.
-- The event ID and consumer receipt stay intact.
CREATE FUNCTION saures_core_dev.replay(event uuid)
 RETURNS boolean LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
 UPDATE saures_core_dev.outbox
 SET state = 'pending', attempts = 0, available_at = clock_timestamp()
 WHERE event_id = event AND delivery = 'internal' AND state IN ('done', 'dead');
 RETURN FOUND;
END $$;
