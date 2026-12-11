-- Isolated synthetic Core prototype. No external delivery jobs are activated here.
CREATE TABLE saures_core_dev.outbox (
 event_id uuid PRIMARY KEY,
 event_type text NOT NULL CHECK (event_type ~ '^[a-z][a-z0-9_.]{1,95}$'),
 schema_version integer NOT NULL CHECK (schema_version > 0),
 aggregate_id text NOT NULL CHECK (length(aggregate_id) BETWEEN 1 AND 128),
 aggregate_version integer NOT NULL CHECK (aggregate_version > 0),
 correlation_id uuid NOT NULL,
 causation_id uuid,
 payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object' AND octet_length(payload::text) <= 16384),
 delivery text NOT NULL CHECK (delivery IN ('internal', 'external')),
 state text NOT NULL DEFAULT 'pending'
   CHECK (state IN ('pending', 'leased', 'retry', 'done', 'dead', 'unknown')),
 occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 available_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 attempts integer NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 5),
 lease_owner uuid,
 lease_until timestamptz,
 lease_generation bigint NOT NULL DEFAULT 0 CHECK (lease_generation >= 0),
 CHECK ((state = 'leased' AND lease_owner IS NOT NULL AND lease_until IS NOT NULL)
     OR (state <> 'leased' AND lease_owner IS NULL AND lease_until IS NULL))
);
CREATE INDEX outbox_available ON saures_core_dev.outbox (available_at, event_id)
 WHERE state IN ('pending', 'retry');
CREATE INDEX outbox_expiring ON saures_core_dev.outbox (lease_until, event_id)
 WHERE state = 'leased';
CREATE TABLE saures_core_dev.consumer_receipt (
 consumer text NOT NULL CHECK (length(consumer) BETWEEN 1 AND 96),
 event_id uuid NOT NULL REFERENCES saures_core_dev.outbox(event_id),
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (consumer, event_id)
);
CREATE FUNCTION saures_core_dev.keep_event_envelope() RETURNS trigger
 LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
 IF (NEW.event_id, NEW.event_type, NEW.schema_version, NEW.aggregate_id,
     NEW.aggregate_version, NEW.correlation_id, NEW.causation_id, NEW.payload,
     NEW.delivery, NEW.occurred_at)
    IS DISTINCT FROM
    (OLD.event_id, OLD.event_type, OLD.schema_version, OLD.aggregate_id,
     OLD.aggregate_version, OLD.correlation_id, OLD.causation_id, OLD.payload,
     OLD.delivery, OLD.occurred_at) THEN
   RAISE EXCEPTION 'The outbox event envelope is immutable';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER outbox_envelope BEFORE UPDATE ON saures_core_dev.outbox
 FOR EACH ROW EXECUTE FUNCTION saures_core_dev.keep_event_envelope();
