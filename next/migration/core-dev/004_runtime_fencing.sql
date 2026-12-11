ALTER FUNCTION saures_core_dev.claim(uuid, boolean) RENAME TO claim_unfenced;
CREATE FUNCTION saures_core_dev.claim(worker uuid, internal_only boolean DEFAULT false)
 RETURNS SETOF saures_core_dev.outbox LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
 IF NOT pg_try_advisory_xact_lock_shared(1533124402, 222) THEN
   RETURN;
 END IF;
 RETURN QUERY SELECT * FROM saures_core_dev.claim_unfenced(worker, internal_only);
END $$;

CREATE TABLE saures_core_dev.runtime_projection (
 event_id uuid PRIMARY KEY REFERENCES saures_core_dev.outbox(event_id)
);

REVOKE ALL ON ALL TABLES IN SCHEMA saures_core_dev FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA saures_core_dev FROM PUBLIC;
