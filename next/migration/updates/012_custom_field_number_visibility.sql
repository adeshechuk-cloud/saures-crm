-- Apply once to an isolated synthetic pilot already upgraded with update 011.
BEGIN;
SET LOCAL search_path TO pg_catalog;
SET LOCAL lock_timeout TO '5s';
SELECT pg_catalog.pg_advisory_xact_lock(1533124402, 222);
DO $$ BEGIN
 IF current_database() <> 'saures_demo' OR current_user <> 'saures_demo'
    OR (SELECT value FROM saures_pilot.meta WHERE key='mode') IS DISTINCT FROM 'demo'
    OR to_regclass('saures_pilot.pilot_custom_field_definitions') IS NULL
    OR to_regclass('saures_pilot.pilot_custom_field_values') IS NULL THEN
   RAISE EXCEPTION 'Synthetic pilot database with update 011 required';
 END IF;
 IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='saures_pilot' AND table_name='pilot_custom_field_definitions' AND column_name='visible')
    OR EXISTS(SELECT 1 FROM pg_constraint WHERE conrelid='saures_pilot.pilot_custom_field_values'::regclass AND conname='pilot_custom_field_values_typed_value_check') THEN
   RAISE EXCEPTION 'Update 012 already applied or partial custom field schema';
 END IF;
END $$;

-- R21 custom-field upgrade body. DevOps owns outer guarded migration 012 transaction.
ALTER TABLE saures_pilot.pilot_custom_field_definitions ADD COLUMN visible boolean NOT NULL DEFAULT true;
ALTER TABLE saures_pilot.pilot_custom_field_definitions DROP CONSTRAINT pilot_custom_field_definitions_field_type_check;
ALTER TABLE saures_pilot.pilot_custom_field_definitions ADD CONSTRAINT pilot_custom_field_definitions_field_type_check CHECK(field_type IN ('text','multiline','integer','number','date','select','multiselect','boolean','link'));
-- R20 typed CHECK was unnamed. Resolve exactly one prior constraint by its
-- catalog definition; never drop the independent concrete-reference CHECK.
DO $$
DECLARE old_name text; found integer;
BEGIN
 SELECT count(*),min(conname::text) INTO found,old_name FROM pg_constraint
 WHERE conrelid='saures_pilot.pilot_custom_field_values'::regclass AND contype='c'
 AND pg_get_constraintdef(oid) LIKE '%jsonb_typeof(value)%' AND pg_get_constraintdef(oid) LIKE '%integer%';
 IF found<>1 THEN RAISE EXCEPTION 'Expected exactly one R20 custom-field typed value constraint'; END IF;
 EXECUTE format('ALTER TABLE saures_pilot.pilot_custom_field_values DROP CONSTRAINT %I',old_name);
END $$;
ALTER TABLE saures_pilot.pilot_custom_field_values ADD CONSTRAINT pilot_custom_field_values_typed_value_check CHECK(jsonb_typeof(value)='null' OR CASE field_type
   WHEN 'boolean' THEN jsonb_typeof(value)='boolean'
   WHEN 'integer' THEN CASE WHEN jsonb_typeof(value)='number' THEN (value#>>'{}')::numeric BETWEEN -9007199254740991 AND 9007199254740991 AND trunc((value#>>'{}')::numeric)=(value#>>'{}')::numeric ELSE false END
   WHEN 'number' THEN CASE WHEN jsonb_typeof(value)='string' AND (value#>>'{}') ~ '^-?(0|[1-9][0-9]{0,11})(\.[0-9]{1,6})?$' THEN NOT ((value#>>'{}') LIKE '-%' AND (value#>>'{}')::numeric=0) ELSE false END
   WHEN 'multiselect' THEN CASE WHEN jsonb_typeof(value)='array' THEN jsonb_array_length(value) BETWEEN 1 AND 50 ELSE false END
   WHEN 'text' THEN jsonb_typeof(value)='string' AND length(value#>>'{}')<=4096
   WHEN 'multiline' THEN jsonb_typeof(value)='string' AND length(value#>>'{}')<=4096
   WHEN 'date' THEN jsonb_typeof(value)='string' AND length(value#>>'{}')=10
   WHEN 'select' THEN jsonb_typeof(value)='string' AND length(value#>>'{}') BETWEEN 1 AND 120
   WHEN 'link' THEN jsonb_typeof(value)='string' AND length(value#>>'{}') BETWEEN 1 AND 2048
   ELSE false END);
COMMIT;
