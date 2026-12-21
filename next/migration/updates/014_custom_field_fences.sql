-- Apply once to a dedicated synthetic pilot already upgraded with update 013.
BEGIN;
SET LOCAL search_path TO pg_catalog;
SET LOCAL lock_timeout TO '5s';
SELECT pg_catalog.pg_advisory_xact_lock(1533124402, 222);
DO $$ BEGIN
 IF current_database() <> 'saures_demo' OR current_user <> 'saures_demo'
    OR (SELECT value FROM saures_pilot.meta WHERE key='mode') IS DISTINCT FROM 'demo' THEN
   RAISE EXCEPTION 'Synthetic demo identity required for update 014';
 END IF;
 IF EXISTS(SELECT 1 FROM unnest(ARRAY['pilot_custom_field_definitions','pilot_custom_field_values','pilot_lead_pipelines','pilot_deal_pipelines','pilot_lead_pipeline_stages','pilot_deal_pipeline_stages','pilot_lead_stage_history','pilot_deal_stage_history','pilot_task_assignment_requests']) t(name) WHERE to_regclass('saures_pilot.'||name) IS NULL)
    OR (SELECT count(*) FROM information_schema.columns WHERE table_schema='saures_pilot' AND table_name IN ('leads','deals') AND column_name='pipeline_stage_id' AND data_type='bigint' AND is_nullable='NO')<>2 THEN
   RAISE EXCEPTION 'Synthetic demo update 013 required';
 END IF;
 IF to_regclass('saures_pilot.pilot_custom_field_fences') IS NOT NULL THEN
   RAISE EXCEPTION 'Update 014 already applied or partial R23 schema';
 END IF;
END $$;

-- Preserve historical R22 custom values and gaps; no fabricated required values.
-- R23 required-field configuration fence: fixed rows, not business data.
CREATE TABLE saures_pilot.pilot_custom_field_fences (
 entity text CONSTRAINT pilot_custom_field_fences_pkey PRIMARY KEY CONSTRAINT pilot_custom_field_fences_entity_check CHECK(entity IN ('client','company','contact','lead','deal')),
 revision bigint NOT NULL DEFAULT 1 CONSTRAINT pilot_custom_field_fences_revision_check CHECK(revision>0)
);
INSERT INTO saures_pilot.pilot_custom_field_fences(entity) VALUES ('client'),('company'),('contact'),('lead'),('deal');
COMMIT;
