-- Disposable W1.5 transaction fixture. It has no API, external adapter or credentials.
CREATE SCHEMA saures_inbox_dev;
REVOKE ALL ON SCHEMA saures_inbox_dev FROM PUBLIC;

CREATE TABLE saures_inbox_dev.connection (
  id text PRIMARY KEY,
  scope text NOT NULL,
  stream text NOT NULL,
  generation bigint NOT NULL CHECK (generation > 0),
  active boolean NOT NULL,
  UNIQUE (id, stream)
);

CREATE TABLE saures_inbox_dev.cursor_state (
  connection_id text NOT NULL,
  stream text NOT NULL,
  checkpoint text NOT NULL,
  version bigint NOT NULL CHECK (version > 0),
  PRIMARY KEY (connection_id, stream),
  FOREIGN KEY (connection_id, stream) REFERENCES saures_inbox_dev.connection(id, stream)
);

CREATE TABLE saures_inbox_dev.inbox (
  connection_id text NOT NULL REFERENCES saures_inbox_dev.connection(id),
  delivery_id text NOT NULL,
  canonical_hash text NOT NULL CHECK (canonical_hash ~ '^[0-9a-f]{64}$'),
  received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (connection_id, delivery_id)
);

CREATE TABLE saures_inbox_dev.synthetic_effect (
  connection_id text NOT NULL,
  delivery_id text NOT NULL,
  PRIMARY KEY (connection_id, delivery_id),
  FOREIGN KEY (connection_id, delivery_id) REFERENCES saures_inbox_dev.inbox(connection_id, delivery_id)
);

CREATE FUNCTION saures_inbox_dev.apply(
  p_connection text, p_scope text, p_generation bigint, p_stream text,
  p_delivery text, p_hash text, p_expected_version bigint, p_checkpoint text
) RETURNS text
LANGUAGE plpgsql
SET search_path = pg_catalog
AS $$
DECLARE
  prior_hash text;
BEGIN
  -- This scope represents a previously authenticated synthetic caller. Lock
  -- connection state so revocation and delivery use the same serialization point.
  PERFORM 1 FROM saures_inbox_dev.connection
  WHERE id = p_connection AND scope = p_scope AND stream = p_stream
    AND generation = p_generation AND active
  FOR UPDATE;
  IF NOT FOUND THEN
    RETURN 'denied';
  END IF;

  IF p_delivery IS NULL OR char_length(p_delivery) NOT BETWEEN 1 AND 100
    OR p_hash IS NULL OR p_hash !~ '^[0-9a-f]{64}$'
    OR p_expected_version IS NULL OR p_expected_version < 1
    OR p_checkpoint IS NULL OR char_length(p_checkpoint) NOT BETWEEN 1 AND 256 THEN
    RETURN 'invalid';
  END IF;

  SELECT canonical_hash INTO prior_hash FROM saures_inbox_dev.inbox
    WHERE connection_id = p_connection AND delivery_id = p_delivery;
  IF FOUND THEN
    RETURN CASE WHEN prior_hash = p_hash THEN 'duplicate' ELSE 'hash_conflict' END;
  END IF;

  UPDATE saures_inbox_dev.cursor_state
    SET checkpoint = p_checkpoint, version = version + 1
    WHERE connection_id = p_connection AND stream = p_stream AND version = p_expected_version;
  IF NOT FOUND THEN
    RETURN 'stale_cursor';
  END IF;

  INSERT INTO saures_inbox_dev.inbox(connection_id, delivery_id, canonical_hash)
    VALUES (p_connection, p_delivery, p_hash);
  INSERT INTO saures_inbox_dev.synthetic_effect(connection_id, delivery_id)
    VALUES (p_connection, p_delivery);
  RETURN 'applied';
END
$$;

REVOKE ALL ON FUNCTION saures_inbox_dev.apply(text, text, bigint, text, text, text, bigint, text) FROM PUBLIC;

INSERT INTO saures_inbox_dev.connection VALUES
  ('a','scope-a','orders',1,true), ('b','scope-b','orders',1,true);
INSERT INTO saures_inbox_dev.cursor_state VALUES
  ('a','orders','initial-a',1), ('b','orders','initial-b',1);
