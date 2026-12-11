-- A projection writer must own the current internal lease and its consumer receipt.
CREATE FUNCTION saures_core_dev.write_runtime_projection(
 event uuid, worker uuid, generation bigint, expected integer
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
 PERFORM saures_core_dev.require_runtime_version(expected);
 PERFORM 1 FROM saures_core_dev.outbox o
 WHERE o.event_id = event AND o.event_type = 'core.synthetic.projection'
   AND o.schema_version = 1 AND o.delivery = 'internal' AND o.state = 'leased'
   AND o.lease_owner = worker AND o.lease_generation = generation
   AND o.lease_until > clock_timestamp()
 FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'An active projection lease is required'; END IF;
 IF NOT EXISTS (SELECT 1 FROM saures_core_dev.consumer_receipt r
                WHERE r.event_id = event AND r.consumer = 'core-runtime-projection') THEN
   RAISE EXCEPTION 'A projection consumer receipt is required';
 END IF;
 INSERT INTO saures_core_dev.runtime_projection(event_id) VALUES (event);
END $$;
REVOKE ALL ON FUNCTION saures_core_dev.write_runtime_projection(uuid,uuid,bigint,integer) FROM PUBLIC;
