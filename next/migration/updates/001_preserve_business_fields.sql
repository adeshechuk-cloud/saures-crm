-- Apply once to an existing synthetic v0.19.0 PostgreSQL schema during maintenance.
BEGIN;
SET LOCAL search_path TO pg_catalog;
SET LOCAL lock_timeout TO '5s';
DO $$ BEGIN
 IF current_database() <> 'saures_demo' OR current_user <> 'saures_demo'
    OR (SELECT value FROM saures_pilot.meta WHERE key='mode') IS DISTINCT FROM 'demo' THEN
   RAISE EXCEPTION 'Synthetic pilot database required';
 END IF;
END $$;
ALTER TABLE saures_pilot.products
 ADD COLUMN description text NOT NULL DEFAULT '',
 ADD COLUMN created text NOT NULL DEFAULT '',
 ADD COLUMN updated text NOT NULL DEFAULT '';
ALTER TABLE saures_pilot.orders
 ADD COLUMN address text NOT NULL DEFAULT '',
 ADD COLUMN delivery_method text NOT NULL DEFAULT '',
 ADD COLUMN notes text NOT NULL DEFAULT '',
 ADD COLUMN updated text NOT NULL DEFAULT '';
ALTER TABLE saures_pilot.tasks ADD COLUMN notes text NOT NULL DEFAULT '';
COMMIT;
