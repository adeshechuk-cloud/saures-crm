-- Apply once to a dedicated synthetic pilot already upgraded with update 017.
BEGIN;
SET LOCAL search_path TO pg_catalog;
SET LOCAL lock_timeout TO '5s';
SELECT pg_catalog.pg_advisory_xact_lock(1533124402, 222);
DO $$ BEGIN
 IF current_database() <> 'saures_demo' OR current_user <> 'saures_demo' OR (SELECT value FROM saures_pilot.meta WHERE key='mode') IS DISTINCT FROM 'demo' THEN
   RAISE EXCEPTION 'Synthetic demo identity required for update 018';
 END IF;
 IF EXISTS(SELECT 1 FROM unnest(ARRAY['pilot_deal_item_sets','pilot_deal_items','pilot_deal_item_history','pilot_catalog_product_draft_batches','pilot_catalog_product_draft_promotions']) t(name) WHERE to_regclass('saures_pilot.'||name) IS NULL)
    OR (SELECT count(*) FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_deal_item_sets'::regclass AND convalidated AND conname IN ('pilot_deal_item_sets_pkey','pilot_deal_item_sets_deal_fk','pilot_deal_item_sets_revision_check','pilot_deal_item_sets_total_check','pilot_deal_item_sets_actor_fk'))<>5
    OR (SELECT count(*) FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_deal_items'::regclass AND convalidated AND conname IN ('pilot_deal_items_pkey','pilot_deal_items_set_fk','pilot_deal_items_kind_check','pilot_deal_items_product_fk','pilot_deal_items_column_fk','pilot_deal_items_snapshot_check','pilot_deal_items_unit_check','pilot_deal_items_quantity_check','pilot_deal_items_discount_check','pilot_deal_items_override_check','pilot_deal_items_line_range_check','pilot_deal_items_creator_fk','pilot_deal_items_id_deal_key','pilot_deal_items_kind_fk_check','pilot_deal_items_snapshot_identity_check','pilot_deal_items_snapshot_amount_check','pilot_deal_items_snapshot_vat_check','pilot_deal_items_snapshot_origin_check','pilot_deal_items_override_pair_check','pilot_deal_items_line_rounding_check'))<>20
    OR (SELECT count(*) FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_deal_item_history'::regclass AND convalidated AND conname IN ('pilot_deal_item_history_pkey','pilot_deal_item_history_set_fk','pilot_deal_item_history_action_check','pilot_deal_item_history_before_check','pilot_deal_item_history_after_check','pilot_deal_item_history_actor_fk','pilot_deal_item_history_revision_check','pilot_deal_item_history_deal_revision_key','pilot_deal_item_history_item_fk','pilot_deal_item_history_kind_check','pilot_deal_item_history_state_check'))<>11
    OR (SELECT count(*) FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_catalog_product_draft_batches'::regclass AND convalidated AND conname IN ('pilot_catalog_draft_batches_pkey','pilot_catalog_draft_batches_actor_fk','pilot_catalog_draft_batches_request_id_check','pilot_catalog_draft_batches_request_hash_check','pilot_catalog_draft_batches_plan_hash_check','pilot_catalog_draft_batches_source_label_check','pilot_catalog_draft_batches_source_size_check','pilot_catalog_draft_batches_candidate_count_check','pilot_catalog_draft_batches_ignored_count_check','pilot_catalog_draft_batches_candidates_check','pilot_catalog_draft_batches_actor_request_key'))<>11
    OR (SELECT count(*) FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_catalog_product_draft_promotions'::regclass AND convalidated AND conname IN ('pilot_catalog_draft_promotions_pkey','pilot_catalog_draft_promotions_draft_fk','pilot_catalog_draft_promotions_sku_check','pilot_catalog_draft_promotions_actor_fk','pilot_catalog_draft_promotions_request_id_check','pilot_catalog_draft_promotions_request_hash_check','pilot_catalog_draft_promotions_product_fk','pilot_catalog_draft_promotions_product_key','pilot_catalog_draft_promotions_batch_fk','pilot_catalog_draft_promotions_batch_key','pilot_catalog_draft_promotions_actor_request_key','pilot_catalog_draft_promotions_draft_sku_key'))<>12
    OR (SELECT count(*) FROM pg_catalog.pg_trigger WHERE NOT tgisinternal AND tgenabled IN ('O','A') AND (tgrelid,tgname) IN (('saures_pilot.pilot_deal_items'::regclass,'pilot_deal_item_snapshot_immutable'),('saures_pilot.pilot_deal_item_history'::regclass,'pilot_deal_item_history_immutable'),('saures_pilot.pilot_deal_item_sets'::regclass,'pilot_deal_item_set_immutable')))<>3
    OR (SELECT count(*) FROM pg_catalog.pg_trigger WHERE NOT tgisinternal AND tgenabled IN ('O','A') AND tgdeferrable AND tginitdeferred AND (tgrelid,tgname) IN (('saures_pilot.pilot_deal_item_sets'::regclass,'pilot_deal_item_sets_total'),('saures_pilot.pilot_deal_items'::regclass,'pilot_deal_items_total'),('saures_pilot.deals'::regclass,'pilot_deal_amount_total')))<>3 THEN
   RAISE EXCEPTION 'Synthetic demo update 017 required'; END IF;
 IF to_regclass('saures_pilot.pilot_catalog_product_promotion_archives') IS NOT NULL OR EXISTS(SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='saures_pilot' AND p.proname IN ('r27_promotion_archive_immutable','r27_archived_product_immutable','r27_promotion_archive_binding','r27_archived_product_reference_guard')) THEN
   RAISE EXCEPTION 'Update 018 already applied or partial R27 schema'; END IF;
END $$;

-- R27 archive-only compensation for an unused synthetic promotion. Never delete or reverse its price history.
CREATE TABLE saures_pilot.pilot_catalog_product_promotion_archives (
 promotion_id bigint CONSTRAINT pilot_catalog_promotion_archives_pkey PRIMARY KEY CONSTRAINT pilot_catalog_promotion_archives_promotion_fk REFERENCES saures_pilot.pilot_catalog_product_draft_promotions(id),
 actor_id bigint NOT NULL CONSTRAINT pilot_catalog_promotion_archives_actor_fk REFERENCES saures_pilot.users(id),
 request_id text NOT NULL CONSTRAINT pilot_catalog_promotion_archives_request_id_check CHECK(request_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
 request_hash text NOT NULL CONSTRAINT pilot_catalog_promotion_archives_request_hash_check CHECK(request_hash ~ '^[0-9a-f]{64}$'),
 archive_hash text NOT NULL CONSTRAINT pilot_catalog_promotion_archives_archive_hash_check CHECK(archive_hash ~ '^[0-9a-f]{64}$'),
 product_snapshot jsonb NOT NULL CONSTRAINT pilot_catalog_promotion_archives_snapshot_check CHECK((jsonb_typeof(product_snapshot)='object' AND product_snapshot ?& ARRAY['id','sku','name','category','retail','dealer','stock','active','description','created','updated'] AND product_snapshot - ARRAY['id','sku','name','category','retail','dealer','stock','active','description','created','updated']='{}'::jsonb AND product_snapshot->'active'='"0"'::jsonb) IS TRUE),
 archived_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
 CONSTRAINT pilot_catalog_promotion_archives_actor_request_key UNIQUE(actor_id,request_id)
);
CREATE FUNCTION saures_pilot.r27_promotion_archive_immutable() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$ BEGIN
 RAISE EXCEPTION 'Promotion archive receipt is immutable' USING ERRCODE='23514';
END $$;
CREATE TRIGGER pilot_catalog_promotion_archive_immutable BEFORE UPDATE OR DELETE ON saures_pilot.pilot_catalog_product_promotion_archives FOR EACH ROW EXECUTE FUNCTION saures_pilot.r27_promotion_archive_immutable();
CREATE FUNCTION saures_pilot.r27_archived_product_immutable() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$ BEGIN
 IF EXISTS(SELECT 1 FROM saures_pilot.pilot_catalog_product_promotion_archives a JOIN saures_pilot.pilot_catalog_product_draft_promotions pr ON pr.id=a.promotion_id WHERE pr.product_id=OLD.id) THEN
   RAISE EXCEPTION 'Archived synthetic product is immutable' USING ERRCODE='23514';
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF; RETURN NEW;
END $$;
CREATE TRIGGER pilot_catalog_archived_product_immutable BEFORE UPDATE OR DELETE ON saures_pilot.products FOR EACH ROW EXECUTE FUNCTION saures_pilot.r27_archived_product_immutable();
-- Service locks the promoted product and reference tables before compensation.
-- This additional insert guard checks exact post-archive legacy state and retained price batch.
CREATE FUNCTION saures_pilot.r27_promotion_archive_binding() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE actual jsonb; batch_status text;
BEGIN
 SELECT jsonb_build_object('id',p.id::text,'sku',p.sku,'name',p.name,'category',p.category,'retail',p.retail::text,'dealer',p.dealer::text,'stock',p.stock::text,'active',p.active::text,'description',p.description,'created',p.created,'updated',p.updated), b.status
 INTO actual,batch_status FROM saures_pilot.pilot_catalog_product_draft_promotions pr JOIN saures_pilot.products p ON p.id=pr.product_id JOIN saures_pilot.pilot_catalog_import_batches b ON b.id=pr.price_batch_id WHERE pr.id=NEW.promotion_id FOR UPDATE OF p;
 IF actual IS NULL OR actual->>'active' IS DISTINCT FROM '0' OR actual IS DISTINCT FROM NEW.product_snapshot OR batch_status IS DISTINCT FROM 'applied' THEN
   RAISE EXCEPTION 'Promotion archive receipt does not bind inactive product and retained batch' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER pilot_catalog_promotion_archive_binding BEFORE INSERT ON saures_pilot.pilot_catalog_product_promotion_archives FOR EACH ROW EXECUTE FUNCTION saures_pilot.r27_promotion_archive_binding();
-- Product-reference fence: serialize every new/changed reference with archive's product row FOR UPDATE.
-- In READ COMMITTED the separate receipt query sees the committed archive after the lock;
-- stale REPEATABLE READ/SERIALIZABLE snapshots fail on a concurrently changed product tuple.
-- Existing unchanged historical references and ordinary inactive products are not restricted here.
CREATE FUNCTION saures_pilot.r27_archived_product_reference_guard() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE target_id bigint;
BEGIN
 IF TG_ARGV[0]='mapping' THEN
   IF NEW.entity<>'product' THEN RETURN NEW; END IF;
   IF TG_OP='UPDATE' AND NEW.entity IS NOT DISTINCT FROM OLD.entity AND NEW.entity_id IS NOT DISTINCT FROM OLD.entity_id THEN RETURN NEW; END IF;
   target_id=NEW.entity_id;
 ELSE
   IF TG_OP='UPDATE' AND NEW.product_id IS NOT DISTINCT FROM OLD.product_id THEN RETURN NEW; END IF;
   target_id=NEW.product_id;
 END IF;
 IF target_id IS NULL THEN RETURN NEW; END IF;
 PERFORM 1 FROM saures_pilot.products WHERE id=target_id FOR SHARE;
 IF EXISTS(SELECT 1 FROM saures_pilot.pilot_catalog_product_promotion_archives a JOIN saures_pilot.pilot_catalog_product_draft_promotions p ON p.id=a.promotion_id WHERE p.product_id=target_id) THEN
   RAISE EXCEPTION 'Archived synthetic product cannot acquire new reference' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER r27_archived_ref_order_items BEFORE INSERT OR UPDATE OF product_id ON saures_pilot.order_items FOR EACH ROW EXECUTE FUNCTION saures_pilot.r27_archived_product_reference_guard('product');
CREATE TRIGGER r27_archived_ref_quote_items BEFORE INSERT OR UPDATE OF product_id ON saures_pilot.quote_items FOR EACH ROW EXECUTE FUNCTION saures_pilot.r27_archived_product_reference_guard('product');
CREATE TRIGGER r27_archived_ref_pilot_deal_items BEFORE INSERT OR UPDATE OF product_id ON saures_pilot.pilot_deal_items FOR EACH ROW EXECUTE FUNCTION saures_pilot.r27_archived_product_reference_guard('product');
CREATE TRIGGER r27_archived_ref_service_devices BEFORE INSERT OR UPDATE OF product_id ON saures_pilot.service_devices FOR EACH ROW EXECUTE FUNCTION saures_pilot.r27_archived_product_reference_guard('product');
CREATE TRIGGER r27_archived_ref_local_price_columns BEFORE INSERT OR UPDATE OF product_id ON saures_pilot.local_price_columns FOR EACH ROW EXECUTE FUNCTION saures_pilot.r27_archived_product_reference_guard('product');
CREATE TRIGGER r27_archived_ref_local_dealer_prices BEFORE INSERT OR UPDATE OF product_id ON saures_pilot.local_dealer_prices FOR EACH ROW EXECUTE FUNCTION saures_pilot.r27_archived_product_reference_guard('product');
CREATE TRIGGER r27_archived_ref_pilot_unf_product_snapshots BEFORE INSERT OR UPDATE OF product_id ON saures_pilot.pilot_unf_product_snapshots FOR EACH ROW EXECUTE FUNCTION saures_pilot.r27_archived_product_reference_guard('product');
CREATE TRIGGER r27_archived_ref_pilot_unf_mappings BEFORE INSERT OR UPDATE OF entity,entity_id ON saures_pilot.pilot_unf_mappings FOR EACH ROW EXECUTE FUNCTION saures_pilot.r27_archived_product_reference_guard('mapping');
CREATE TRIGGER r27_archived_ref_pilot_bitrix_mappings BEFORE INSERT OR UPDATE OF entity,entity_id ON saures_pilot.pilot_bitrix_mappings FOR EACH ROW EXECUTE FUNCTION saures_pilot.r27_archived_product_reference_guard('mapping');

COMMIT;
