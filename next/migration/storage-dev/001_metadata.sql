-- Rehearsal schema. No grants to application runtime or external transports.
BEGIN;
SET LOCAL search_path = pg_catalog;
DO $guard$
BEGIN
  IF current_database() <> 'saures_demo' OR current_user <> 'saures_demo'
     OR (SELECT value FROM saures_pilot.meta WHERE key='mode') IS DISTINCT FROM 'demo' THEN
    RAISE EXCEPTION 'Storage rehearsal requires the dedicated synthetic database';
  END IF;
END
$guard$;
CREATE SCHEMA saures_storage_dev;
CREATE TABLE saures_storage_dev.files (
  id uuid PRIMARY KEY,
  order_id bigint NOT NULL REFERENCES saures_pilot.orders(id),
  uploaded_by bigint NOT NULL REFERENCES saures_pilot.users(id)
);
CREATE TABLE saures_storage_dev.versions (
  file_id uuid NOT NULL REFERENCES saures_storage_dev.files(id),
  version integer NOT NULL CHECK (version > 0),
  object_key text NOT NULL UNIQUE CHECK (object_key ~ '^[0-9a-f]{32}$'),
  bytes integer NOT NULL CHECK (bytes BETWEEN 1 AND 65536),
  sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
  detected_type text NOT NULL CHECK (detected_type = 'text/plain'),
  state text NOT NULL DEFAULT 'quarantine' CHECK (state IN ('quarantine','available','deleted')),
  PRIMARY KEY (file_id, version)
);
CREATE FUNCTION saures_storage_dev.protect_version() RETURNS trigger LANGUAGE plpgsql
 SET search_path = pg_catalog AS $guard$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.state <> 'quarantine' THEN RAISE EXCEPTION 'A new file requires quarantine'; END IF;
    RETURN NEW;
  END IF;
  IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'Keep the version audit record'; END IF;
  IF (NEW.file_id,NEW.version,NEW.object_key,NEW.sha256,NEW.bytes,NEW.detected_type)
     IS DISTINCT FROM (OLD.file_id,OLD.version,OLD.object_key,OLD.sha256,OLD.bytes,OLD.detected_type)
     OR NOT ((OLD.state='quarantine' AND NEW.state IN ('available','deleted'))
             OR (OLD.state='available' AND NEW.state='deleted')) THEN
    RAISE EXCEPTION 'Invalid file version transition';
  END IF;
  RETURN NEW;
END
$guard$;
CREATE TRIGGER protect_version BEFORE INSERT OR UPDATE OR DELETE ON saures_storage_dev.versions
 FOR EACH ROW EXECUTE FUNCTION saures_storage_dev.protect_version();

-- The synthetic adapter supplies the authenticated actor, never a browser-supplied owner claim.
CREATE FUNCTION saures_storage_dev.readable_version(actor bigint, file uuid, generation integer)
 RETURNS SETOF saures_storage_dev.versions LANGUAGE sql STABLE SET search_path = pg_catalog AS $acl$
  SELECT v.* FROM saures_storage_dev.versions v
  JOIN saures_storage_dev.files f ON f.id=v.file_id
  JOIN saures_pilot.orders o ON o.id=f.order_id
  JOIN saures_pilot.users u ON u.id=actor AND u.active=1
  WHERE v.file_id=file AND v.version=generation AND v.state='available' AND o.owner_id=actor;
$acl$;
REVOKE ALL ON SCHEMA saures_storage_dev FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA saures_storage_dev FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA saures_storage_dev FROM PUBLIC;
COMMIT;
