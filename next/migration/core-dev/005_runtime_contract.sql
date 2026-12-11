-- Expose a narrow, versioned API to synthetic internal workers.
CREATE FUNCTION saures_core_dev.require_runtime_version(expected integer)
 RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
 IF NOT pg_try_advisory_xact_lock_shared(1533124402, 222) THEN
   RAISE EXCEPTION 'Core migration in progress';
 END IF;
 IF expected IS NULL OR expected IS DISTINCT FROM
    (SELECT max(version) FROM saures_core_dev.migration_history) THEN
   RAISE EXCEPTION 'Incompatible Core schema version';
 END IF;
END $$;

CREATE FUNCTION saures_core_dev.claim_internal(worker uuid, expected integer)
 RETURNS SETOF saures_core_dev.outbox LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
 PERFORM saures_core_dev.require_runtime_version(expected);
 RETURN QUERY SELECT * FROM saures_core_dev.claim(worker, true);
END $$;

CREATE FUNCTION saures_core_dev.receive_internal(
 event uuid, worker uuid, generation bigint, handler text, expected integer
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
 PERFORM saures_core_dev.require_runtime_version(expected);
 RETURN saures_core_dev.receive(event, worker, generation, handler);
END $$;

CREATE FUNCTION saures_core_dev.finish_internal(
 event uuid, worker uuid, generation bigint, outcome text, expected integer
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
 PERFORM saures_core_dev.require_runtime_version(expected);
 PERFORM 1 FROM saures_core_dev.outbox WHERE event_id = event AND delivery = 'internal';
 IF NOT FOUND THEN RETURN false; END IF;
 RETURN saures_core_dev.finish(event, worker, generation, outcome);
END $$;

REVOKE ALL ON FUNCTION saures_core_dev.require_runtime_version(integer),
 saures_core_dev.claim_internal(uuid, integer),
 saures_core_dev.receive_internal(uuid, uuid, bigint, text, integer),
 saures_core_dev.finish_internal(uuid, uuid, bigint, text, integer) FROM PUBLIC;
