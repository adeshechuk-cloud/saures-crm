-- Apply once to a synthetic pilot already upgraded with update 001.
BEGIN;
SET LOCAL search_path TO pg_catalog;
SET LOCAL lock_timeout TO '5s';
DO $$ BEGIN
 IF current_database() <> 'saures_demo' OR current_user <> 'saures_demo'
    OR (SELECT value FROM saures_pilot.meta WHERE key='mode') IS DISTINCT FROM 'demo'
    OR NOT EXISTS (
      SELECT 1 FROM information_schema.columns
      WHERE table_schema='saures_pilot' AND table_name='orders' AND column_name='delivery_method'
    ) THEN
   RAISE EXCEPTION 'Synthetic pilot database with update 001 required';
 END IF;
END $$;
CREATE TABLE saures_pilot.audit (id bigint PRIMARY KEY, user_id bigint REFERENCES saures_pilot.users(id), action text NOT NULL, entity text NOT NULL, entity_id bigint, detail text NOT NULL, created text NOT NULL);
CREATE TABLE saures_pilot.order_history (id bigint PRIMARY KEY, order_id bigint NOT NULL REFERENCES saures_pilot.orders(id), actor_id bigint NOT NULL REFERENCES saures_pilot.users(id), action text NOT NULL, detail text NOT NULL, created text NOT NULL);
CREATE TABLE saures_pilot.interactions (id bigint PRIMARY KEY, client_id bigint NOT NULL REFERENCES saures_pilot.clients(id), kind text NOT NULL, subject text NOT NULL, notes text NOT NULL, occurred text NOT NULL, author_id bigint NOT NULL REFERENCES saures_pilot.users(id), created text NOT NULL, updated text NOT NULL);
CREATE TABLE saures_pilot.client_merges (id bigint PRIMARY KEY, source_id bigint NOT NULL REFERENCES saures_pilot.clients(id), target_id bigint NOT NULL REFERENCES saures_pilot.clients(id), snapshot text NOT NULL, actor_id bigint NOT NULL REFERENCES saures_pilot.users(id), created text NOT NULL);
CREATE INDEX ON saures_pilot.order_history (order_id, id DESC);
CREATE INDEX ON saures_pilot.interactions (client_id, occurred DESC, id DESC);
CREATE INDEX ON saures_pilot.client_merges (target_id, id DESC);
COMMIT;
