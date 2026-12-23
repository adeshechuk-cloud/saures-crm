import {Injectable,OnModuleInit,OnModuleDestroy,Optional} from '@nestjs/common';
import {PrismaClient} from '@prisma/client';
import {demoDatabaseUrl} from '../../../packages/core/demo-db';
import {traceDatabaseOperation} from './request-evidence';
import {assertRuntimePolicy} from '../../../packages/core/runtime-policy';
export function requireDemo(){assertRuntimePolicy(process.env);if(process.env.SAURES_PILOT_DEMO!=='1')throw Error('Set SAURES_PILOT_DEMO=1 for synthetic demo only');demoDatabaseUrl(process.env.DATABASE_URL)}
@Injectable()
export class Database extends PrismaClient implements OnModuleInit,OnModuleDestroy {
 constructor(@Optional() options?: ConstructorParameters<typeof PrismaClient>[0]) {
  super(options);
  this.$use((parameters, next) => traceDatabaseOperation(() => next(parameters)));
 }
 private async requireAuthRestoreFence() {
  try {
   const [state] = await this.$queryRaw<{hasAuth:boolean; hasFence:boolean}[]>`
    SELECT to_regclass('saures_pilot.pilot_auth_challenges') IS NOT NULL AS "hasAuth",
           to_regprocedure('saures_pilot.auth_restore_ready()') IS NOT NULL AS "hasFence"`;
   if (state && !state.hasAuth && !state.hasFence && process.env.SAURES_SYNTHETIC_AUTH_REQUIRE_FENCE !== '1') return;
   if (state?.hasFence) {
    const [fence] = await this.$queryRaw<{ready:boolean}[]>`
     SELECT saures_pilot.auth_restore_ready() AS ready`;
    if (fence?.ready) return;
   }
  } catch {
   // Keep DB internals and secrets out of the public process error.
  }
  throw Error('Synthetic Auth restore quarantine is unresolved');
 }
 private async requireCommunicationStaging() {
  try {
   // Parse and resolve every field without scanning rows or issuing provider requests.
   await this.$queryRaw`SELECT
    c.mailbox_alias,c.owner_id,c.uidvalidity,c.last_uid,c.revision,c.updated_at,c.previous_last_uid,c.batch_sha256,
    r.mailbox_alias,r.uidvalidity,r.uid,r.disposition,r.raw_sha256,r.payload_sha256,r.message_id,
    s.message_id,s.draft_revision,s.owner_id,s.client_id,s.mailbox_alias,s.sender_alias,s.subject,s.body,
    s.snapshot_sha256,s.request_id,s.prepared_by,s.prepared_at,s.status,s.claim_token,s.wire_sha256,s.claimed_at,s.claim_expires_at,s.outcome_at,
    e.provider,e.account_id,e.entity_key,e.payload_hash,e.binding_hash,e.external_id,e.owner_id,e.client_id,e.messenger_message_id,e.call_id,e.created_at,
    p.provider,p.account_id,p.event_key,p.entity_key,p.received_by,p.received_at,
    k.call_id,k.claim_token,k.claimed_by,k.mode,k.status,k.operation_id,k.result_text,k.result_sha256,k.claimed_at,k.updated_at
    FROM saures_pilot.pilot_mail_imap_cursors c
    CROSS JOIN saures_pilot.pilot_mail_imap_receipts r
    CROSS JOIN saures_pilot.pilot_mail_send_preparations s
    CROSS JOIN saures_pilot.pilot_provider_inbound_entities e
    CROSS JOIN saures_pilot.pilot_provider_inbound_receipts p
    CROSS JOIN saures_pilot.pilot_speechkit_runs k
    LIMIT 0`;
  } catch {
   await this.$disconnect();
   throw Error('Synthetic communication staging schema unavailable; apply update 009');
  }
 }
 private async requireUnknownReviews() {
  try {
   await this.$queryRaw`SELECT
    m.message_id,m.actor_id,m.reason,m.reviewed_at,
    b.message_id,b.draft_revision,b.channel,b.owner_id,b.client_id,b.account_alias,b.chat_alias,b.body,b.snapshot_sha256,b.request_id,b.prepared_by,b.prepared_at,b.status,b.claim_token,b.fixture_id,b.fixture_sha256,b.claimed_by,b.claimed_at,b.claim_expires_at,b.outcome_at,
    r.message_id,r.request_id,r.decision,r.reason,r.reviewed_by,r.reviewed_at,
    k.call_id,k.run_id,k.call_revision,k.actor_id,k.reason,k.reviewed_at
    FROM saures_pilot.pilot_mail_unknown_reviews m
    CROSS JOIN saures_pilot.pilot_messenger_send_preparations b
    CROSS JOIN saures_pilot.pilot_messenger_unknown_reviews r
    CROSS JOIN saures_pilot.pilot_speechkit_unknown_reviews k LIMIT 0`;
  } catch {
   await this.$disconnect();
   throw Error('Synthetic communication review schema unavailable; apply update 010');
  }
 }
 private async requireCustomFields() {
  try {
   await this.$queryRaw`SELECT
    d.id,d.entity,d.code,d.label,d.field_type,d.required,d.sort_order,d.options,d.active,d.revision,
    v.definition_id,v.entity,v.entity_id,v.field_type,v.client_id,v.contact_id,v.lead_id,v.deal_id,v.value,v.revision
    FROM saures_pilot.pilot_custom_field_definitions d
    CROSS JOIN saures_pilot.pilot_custom_field_values v LIMIT 0`;
  } catch {
   await this.$disconnect();
   throw Error('Synthetic custom field schema unavailable; apply update 011');
  }
 }
 private async requireCustomFieldNumberVisibility() {
  try {
   await this.$queryRaw`SELECT visible FROM saures_pilot.pilot_custom_field_definitions LIMIT 0`;
   const [state] = await this.$queryRaw<{ready:boolean}[]>`SELECT
    EXISTS(SELECT 1 FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_custom_field_definitions'::regclass AND conname='pilot_custom_field_definitions_field_type_check' AND contype='c' AND convalidated AND strpos(pg_catalog.pg_get_constraintdef(oid),'''number''')>0)
    AND EXISTS(SELECT 1 FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_custom_field_values'::regclass AND conname='pilot_custom_field_values_typed_value_check' AND contype='c' AND convalidated AND strpos(pg_catalog.pg_get_constraintdef(oid),'''number''')>0) AS ready`;
   if (!state?.ready) throw Error('Custom field constraints unavailable');
  } catch {
   await this.$disconnect();
   throw Error('Synthetic custom field number/visibility schema unavailable; apply update 012');
  }
 }
 private async requirePipelineConfiguration() {
  try {
   await this.$queryRaw`SELECT
    l.pipeline_stage_id,d.pipeline_stage_id,lp.pipeline_key,lp.label,lp.sort_order,lp.active,lp.is_default,lp.revision,lp.default_deal_pipeline_key,
    dp.pipeline_key,dp.label,dp.sort_order,dp.active,dp.is_default,dp.revision,
    ls.id,ls.pipeline_key,ls.semantic,ls.label,ls.color,ls.sort_order,ls.active,ls.legacy,ls.revision,
    ds.id,ds.pipeline_key,ds.semantic,ds.label,ds.color,ds.sort_order,ds.active,ds.legacy,ds.revision,
    lh.id,lh.record_id,lh.from_stage_id,lh.to_stage_id,lh.actor_id,lh.action,lh.created,
    dh.id,dh.record_id,dh.from_stage_id,dh.to_stage_id,dh.actor_id,dh.action,dh.created,
    ar.actor_id,ar.request_id,ar.request_sha256,ar.task_id,ar.result_snapshot
    FROM saures_pilot.leads l CROSS JOIN saures_pilot.deals d
    CROSS JOIN saures_pilot.pilot_lead_pipelines lp CROSS JOIN saures_pilot.pilot_deal_pipelines dp
    CROSS JOIN saures_pilot.pilot_lead_pipeline_stages ls CROSS JOIN saures_pilot.pilot_deal_pipeline_stages ds
    CROSS JOIN saures_pilot.pilot_lead_stage_history lh CROSS JOIN saures_pilot.pilot_deal_stage_history dh
    CROSS JOIN saures_pilot.pilot_task_assignment_requests ar LIMIT 0`;
   const [state] = await this.$queryRaw<{ready:boolean}[]>`SELECT
    (SELECT count(*)=2 FROM information_schema.columns WHERE table_schema='saures_pilot' AND table_name IN ('leads','deals') AND column_name='pipeline_stage_id' AND data_type='bigint' AND is_nullable='NO')
    AND EXISTS(SELECT 1 FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.leads'::regclass AND confrelid='saures_pilot.pilot_lead_pipeline_stages'::regclass AND conname='pilot_lead_record_stage_fk' AND contype='f' AND convalidated AND array_length(conkey,1)=3)
    AND EXISTS(SELECT 1 FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.deals'::regclass AND confrelid='saures_pilot.pilot_deal_pipeline_stages'::regclass AND conname='pilot_deal_record_stage_fk' AND contype='f' AND convalidated AND array_length(conkey,1)=3)
    AND (SELECT count(*)=7 FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_task_assignment_requests'::regclass AND convalidated AND conname IN ('pilot_task_assignment_requests_pkey','pilot_task_assignment_requests_task_id_key','pilot_task_assignment_requests_actor_id_fkey','pilot_task_assignment_requests_task_id_fkey','pilot_task_assignment_requests_check','pilot_task_assignment_requests_request_id_check','pilot_task_assignment_requests_request_sha256_check'))
    AND (SELECT count(*)=10 FROM pg_catalog.pg_trigger t JOIN pg_catalog.pg_class c ON c.oid=t.tgrelid JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='saures_pilot' AND NOT t.tgisinternal AND t.tgenabled IN ('O','A') AND t.tgname IN ('pilot_lead_bind_stage_trg','pilot_deal_bind_stage_trg','pilot_lead_stage_guard_trg','pilot_deal_stage_guard_trg','pilot_lead_pipeline_guard_trg','pilot_deal_pipeline_guard_trg','pilot_lead_default_guard_trg','pilot_deal_default_guard_trg','pilot_lead_history_immutable_trg','pilot_deal_history_immutable_trg')) AS ready`;
   if (!state?.ready) throw Error('Pipeline and task receipt constraints unavailable');
  } catch {
   await this.$disconnect();
   throw Error('Synthetic pipeline and task receipt schema unavailable; apply update 013');
  }
 }
 private async requireCustomFieldFences() {
  try {
   const [state] = await this.$queryRaw<{ready:boolean}[]>`SELECT
    (SELECT count(*)=5 AND count(*) FILTER(WHERE entity IN ('client','company','contact','lead','deal') AND revision>0)=5 FROM saures_pilot.pilot_custom_field_fences)
    AND (SELECT count(*)=3 FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_custom_field_fences'::regclass AND convalidated AND conname IN ('pilot_custom_field_fences_pkey','pilot_custom_field_fences_entity_check','pilot_custom_field_fences_revision_check'))
    AND EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='saures_pilot' AND table_name='pilot_custom_field_fences' AND column_name='entity' AND data_type='text' AND is_nullable='NO')
    AND EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='saures_pilot' AND table_name='pilot_custom_field_fences' AND column_name='revision' AND data_type='bigint' AND is_nullable='NO') AS ready`;
   if (!state?.ready) throw Error('Required custom field fences unavailable');
  } catch {
   await this.$disconnect();
   throw Error('Synthetic required custom field fence schema unavailable; apply update 014');
  }
 }
 private async requireIntegrationSettings() {
  try {
   await this.$queryRaw`SELECT a.id,a.provider,a.account_key,a.label,a.settings,a.active,a.enabled_requested,a.revision,a.checked_revision,a.checked_at,a.check_state,t.account_id,t.user_id,s.account_id,s.slot,s.key_id,s.wrap_nonce,s.wrapped_dek,s.wrap_tag,s.data_nonce,s.ciphertext,s.data_tag FROM saures_pilot.pilot_integration_accounts a CROSS JOIN saures_pilot.pilot_integration_account_staff t CROSS JOIN saures_pilot.pilot_integration_account_secrets s LIMIT 0`;
   const [state] = await this.$queryRaw<{ready:boolean}[]>`SELECT
    (SELECT count(*)=11 FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_integration_accounts'::regclass AND convalidated AND conname IN ('pilot_integration_accounts_pkey','pilot_integration_accounts_provider_check','pilot_integration_accounts_account_key_check','pilot_integration_accounts_label_check','pilot_integration_accounts_settings_check','pilot_integration_accounts_revision_check','pilot_integration_accounts_check_state_check','pilot_integration_accounts_provider_key_key','pilot_integration_accounts_check_coherence','pilot_integration_accounts_intent_check','pilot_integration_accounts_archive_check'))
    AND (SELECT count(*)=3 FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_integration_account_staff'::regclass AND convalidated AND conname IN ('pilot_integration_staff_account_fk','pilot_integration_staff_user_fk','pilot_integration_account_staff_pkey'))
    AND (SELECT count(*)=10 FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_integration_account_secrets'::regclass AND convalidated AND conname IN ('pilot_integration_secret_account_fk','pilot_integration_secret_slot_check','pilot_integration_secret_key_id_check','pilot_integration_secret_wrap_nonce_check','pilot_integration_secret_wrapped_dek_check','pilot_integration_secret_wrap_tag_check','pilot_integration_secret_data_nonce_check','pilot_integration_secret_ciphertext_check','pilot_integration_secret_data_tag_check','pilot_integration_account_secrets_pkey'))
    AND EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='saures_pilot' AND table_name='pilot_integration_accounts' AND column_name='id' AND data_type='bigint' AND is_identity='YES' AND is_nullable='NO')
    AND (SELECT count(*)=6 FROM information_schema.columns WHERE table_schema='saures_pilot' AND table_name='pilot_integration_account_secrets' AND column_name IN ('wrap_nonce','wrapped_dek','wrap_tag','data_nonce','ciphertext','data_tag') AND data_type='bytea' AND is_nullable='NO') AS ready`;
   if (!state?.ready) throw Error('Integration settings constraints unavailable');
  } catch {
   await this.$disconnect();
   throw Error('Synthetic integration settings schema unavailable; apply update 015');
  }
 }
 private async requireCatalogPrices() {
  try {
   await this.$queryRaw`SELECT c.id,c.code,c.label,c.currency,c.vat_mode,c.vat_rate,c.active,c.revision,b.id,b.actor_id,b.request_id,b.request_hash,b.plan_hash,b.source_label,b.source_date,b.changed_count,b.status,b.revision,b.created_at,b.rolled_back_at,b.rolled_back_by,p.product_id,p.column_id,p.amount,p.effective_date,p.source_kind,p.source_label,p.source_column,p.last_batch_id,p.revision,p.updated_by,p.updated_at,h.id,h.product_id,h.column_id,h.action,h.before_value,h.after_value,h.column_revision,h.column_label,h.currency,h.vat_mode,h.vat_rate,h.actor_id,h.batch_id,h.created_at FROM saures_pilot.pilot_catalog_price_columns c CROSS JOIN saures_pilot.pilot_catalog_import_batches b CROSS JOIN saures_pilot.pilot_catalog_prices p CROSS JOIN saures_pilot.pilot_catalog_price_history h LIMIT 0`;
   const [state] = await this.$queryRaw<{ready:boolean}[]>`SELECT
    (SELECT count(*)=10 FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_catalog_price_columns'::regclass AND convalidated AND conname IN ('pilot_catalog_price_columns_pkey','pilot_catalog_price_columns_code_key','pilot_catalog_price_columns_code_check','pilot_catalog_price_columns_label_check','pilot_catalog_price_columns_label_size_check','pilot_catalog_price_columns_currency_check','pilot_catalog_price_columns_vat_mode_check','pilot_catalog_price_columns_vat_rate_check','pilot_catalog_price_columns_vat_coherence','pilot_catalog_price_columns_revision_check'))
    AND (SELECT count(*)=13 FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_catalog_import_batches'::regclass AND convalidated AND conname IN ('pilot_catalog_import_batches_pkey','pilot_catalog_batches_actor_fk','pilot_catalog_batches_request_id_check','pilot_catalog_batches_request_hash_check','pilot_catalog_batches_plan_hash_check','pilot_catalog_batches_source_label_check','pilot_catalog_batches_source_size_check','pilot_catalog_batches_changed_count_check','pilot_catalog_batches_status_check','pilot_catalog_batches_revision_check','pilot_catalog_batches_rollback_actor_fk','pilot_catalog_batches_actor_request_key','pilot_catalog_batches_rollback_coherence'))
    AND (SELECT count(*)=14 FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_catalog_prices'::regclass AND convalidated AND conname IN ('pilot_catalog_prices_product_fk','pilot_catalog_prices_column_fk','pilot_catalog_prices_amount_check','pilot_catalog_prices_source_kind_check','pilot_catalog_prices_source_label_check','pilot_catalog_prices_source_label_size_check','pilot_catalog_prices_source_column_check','pilot_catalog_prices_source_column_size_check','pilot_catalog_prices_batch_fk','pilot_catalog_prices_revision_check','pilot_catalog_prices_updated_by_fk','pilot_catalog_prices_pkey','pilot_catalog_prices_tombstone_check','pilot_catalog_prices_provenance_check'))
    AND (SELECT count(*)=11 FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_catalog_price_history'::regclass AND convalidated AND conname IN ('pilot_catalog_price_history_pkey','pilot_catalog_history_product_fk','pilot_catalog_history_column_fk','pilot_catalog_history_action_check','pilot_catalog_history_before_check','pilot_catalog_history_after_check','pilot_catalog_history_column_revision_check','pilot_catalog_history_vat_mode_check','pilot_catalog_history_actor_fk','pilot_catalog_history_batch_fk','pilot_catalog_history_batch_check'))
    AND (SELECT count(*)=3 FROM information_schema.columns WHERE table_schema='saures_pilot' AND table_name IN ('pilot_catalog_price_columns','pilot_catalog_import_batches','pilot_catalog_price_history') AND column_name='id' AND data_type='bigint' AND is_identity='YES' AND is_nullable='NO')
    AND EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='saures_pilot' AND table_name='pilot_catalog_prices' AND column_name='amount' AND data_type='text' AND is_nullable='YES') AS ready`;
   if (!state?.ready) throw Error('Catalog price schema constraints unavailable');
  } catch {
   await this.$disconnect();
   throw Error('Synthetic catalog price schema unavailable; apply update 016');
  }
 }
 private async requireDealItemsCatalogDrafts() {
  try {
   await this.$queryRaw`SELECT s.deal_id,s.revision,s.total_minor,s.managed,s.actor_id,s.updated_at,i.id,i.deal_id,i.kind,i.product_id,i.column_id,i.snapshot,i.unit_minor,i.quantity,i.discount_bp,i.override_unit_minor,i.override_reason,i.line_total_minor,i.active,i.created_by,i.created_at,i.updated_at,h.id,h.deal_id,h.item_id,h.action,h.before_state,h.after_state,h.actor_id,h.set_revision,h.created_at,b.id,b.actor_id,b.request_id,b.request_hash,b.plan_hash,b.source_label,b.source_date,b.candidate_count,b.ignored_existing_rows,b.candidates,b.created_at,p.id,p.draft_id,p.candidate_sku,p.actor_id,p.request_id,p.request_hash,p.product_id,p.price_batch_id,p.created_at FROM saures_pilot.pilot_deal_item_sets s CROSS JOIN saures_pilot.pilot_deal_items i CROSS JOIN saures_pilot.pilot_deal_item_history h CROSS JOIN saures_pilot.pilot_catalog_product_draft_batches b CROSS JOIN saures_pilot.pilot_catalog_product_draft_promotions p LIMIT 0`;
   const [state] = await this.$queryRaw<{ready:boolean}[]>`SELECT
    (SELECT count(*)=5 FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_deal_item_sets'::regclass AND convalidated AND conname IN ('pilot_deal_item_sets_pkey','pilot_deal_item_sets_deal_fk','pilot_deal_item_sets_revision_check','pilot_deal_item_sets_total_check','pilot_deal_item_sets_actor_fk'))
    AND (SELECT count(*)=20 FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_deal_items'::regclass AND convalidated AND conname IN ('pilot_deal_items_pkey','pilot_deal_items_set_fk','pilot_deal_items_kind_check','pilot_deal_items_product_fk','pilot_deal_items_column_fk','pilot_deal_items_snapshot_check','pilot_deal_items_unit_check','pilot_deal_items_quantity_check','pilot_deal_items_discount_check','pilot_deal_items_override_check','pilot_deal_items_line_range_check','pilot_deal_items_creator_fk','pilot_deal_items_id_deal_key','pilot_deal_items_kind_fk_check','pilot_deal_items_snapshot_identity_check','pilot_deal_items_snapshot_amount_check','pilot_deal_items_snapshot_vat_check','pilot_deal_items_snapshot_origin_check','pilot_deal_items_override_pair_check','pilot_deal_items_line_rounding_check'))
    AND (SELECT count(*)=11 FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_deal_item_history'::regclass AND convalidated AND conname IN ('pilot_deal_item_history_pkey','pilot_deal_item_history_set_fk','pilot_deal_item_history_action_check','pilot_deal_item_history_before_check','pilot_deal_item_history_after_check','pilot_deal_item_history_actor_fk','pilot_deal_item_history_revision_check','pilot_deal_item_history_deal_revision_key','pilot_deal_item_history_item_fk','pilot_deal_item_history_kind_check','pilot_deal_item_history_state_check'))
    AND (SELECT count(*)=11 FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_catalog_product_draft_batches'::regclass AND convalidated AND conname IN ('pilot_catalog_draft_batches_pkey','pilot_catalog_draft_batches_actor_fk','pilot_catalog_draft_batches_request_id_check','pilot_catalog_draft_batches_request_hash_check','pilot_catalog_draft_batches_plan_hash_check','pilot_catalog_draft_batches_source_label_check','pilot_catalog_draft_batches_source_size_check','pilot_catalog_draft_batches_candidate_count_check','pilot_catalog_draft_batches_ignored_count_check','pilot_catalog_draft_batches_candidates_check','pilot_catalog_draft_batches_actor_request_key'))
    AND (SELECT count(*)=12 FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_catalog_product_draft_promotions'::regclass AND convalidated AND conname IN ('pilot_catalog_draft_promotions_pkey','pilot_catalog_draft_promotions_draft_fk','pilot_catalog_draft_promotions_sku_check','pilot_catalog_draft_promotions_actor_fk','pilot_catalog_draft_promotions_request_id_check','pilot_catalog_draft_promotions_request_hash_check','pilot_catalog_draft_promotions_product_fk','pilot_catalog_draft_promotions_product_key','pilot_catalog_draft_promotions_batch_fk','pilot_catalog_draft_promotions_batch_key','pilot_catalog_draft_promotions_actor_request_key','pilot_catalog_draft_promotions_draft_sku_key'))
    AND (SELECT count(*)=4 FROM information_schema.columns WHERE table_schema='saures_pilot' AND table_name IN ('pilot_deal_items','pilot_deal_item_history','pilot_catalog_product_draft_batches','pilot_catalog_product_draft_promotions') AND column_name='id' AND data_type='bigint' AND is_identity='YES' AND is_nullable='NO')
    AND (SELECT count(*)=3 FROM pg_catalog.pg_trigger WHERE NOT tgisinternal AND tgenabled IN ('O','A') AND (tgrelid,tgname) IN (('saures_pilot.pilot_deal_items'::regclass,'pilot_deal_item_snapshot_immutable'),('saures_pilot.pilot_deal_item_history'::regclass,'pilot_deal_item_history_immutable'),('saures_pilot.pilot_deal_item_sets'::regclass,'pilot_deal_item_set_immutable')))
    AND (SELECT count(*)=3 FROM pg_catalog.pg_trigger WHERE NOT tgisinternal AND tgenabled IN ('O','A') AND tgdeferrable AND tginitdeferred AND (tgrelid,tgname) IN (('saures_pilot.pilot_deal_item_sets'::regclass,'pilot_deal_item_sets_total'),('saures_pilot.pilot_deal_items'::regclass,'pilot_deal_items_total'),('saures_pilot.deals'::regclass,'pilot_deal_amount_total'))) AS ready`;
   if (!state?.ready) throw Error('Deal item/catalog draft schema constraints unavailable');
  } catch {
   await this.$disconnect();
   throw Error('Synthetic deal item/catalog draft schema unavailable; apply update 017');
  }
 }
 private async requirePromotionArchive() {
  try {
   await this.$queryRaw`SELECT promotion_id,actor_id,request_id,request_hash,archive_hash,product_snapshot,archived_at FROM saures_pilot.pilot_catalog_product_promotion_archives LIMIT 0`;
   const [state] = await this.$queryRaw<{ready:boolean}[]>`SELECT
    (SELECT count(*)=8 FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_catalog_product_promotion_archives'::regclass AND convalidated AND conname IN ('pilot_catalog_promotion_archives_pkey','pilot_catalog_promotion_archives_promotion_fk','pilot_catalog_promotion_archives_actor_fk','pilot_catalog_promotion_archives_request_id_check','pilot_catalog_promotion_archives_request_hash_check','pilot_catalog_promotion_archives_archive_hash_check','pilot_catalog_promotion_archives_snapshot_check','pilot_catalog_promotion_archives_actor_request_key'))
    AND (SELECT count(*)=3 FROM pg_catalog.pg_trigger WHERE NOT tgisinternal AND tgenabled IN ('O','A') AND (tgrelid,tgname) IN (('saures_pilot.pilot_catalog_product_promotion_archives'::regclass,'pilot_catalog_promotion_archive_immutable'),('saures_pilot.pilot_catalog_product_promotion_archives'::regclass,'pilot_catalog_promotion_archive_binding'),('saures_pilot.products'::regclass,'pilot_catalog_archived_product_immutable')))
    AND (SELECT count(*)=9 FROM pg_catalog.pg_trigger WHERE NOT tgisinternal AND tgenabled IN ('O','A') AND (tgrelid,tgname) IN (('saures_pilot.order_items'::regclass,'r27_archived_ref_order_items'),('saures_pilot.quote_items'::regclass,'r27_archived_ref_quote_items'),('saures_pilot.pilot_deal_items'::regclass,'r27_archived_ref_pilot_deal_items'),('saures_pilot.service_devices'::regclass,'r27_archived_ref_service_devices'),('saures_pilot.local_price_columns'::regclass,'r27_archived_ref_local_price_columns'),('saures_pilot.local_dealer_prices'::regclass,'r27_archived_ref_local_dealer_prices'),('saures_pilot.pilot_unf_product_snapshots'::regclass,'r27_archived_ref_pilot_unf_product_snapshots'),('saures_pilot.pilot_unf_mappings'::regclass,'r27_archived_ref_pilot_unf_mappings'),('saures_pilot.pilot_bitrix_mappings'::regclass,'r27_archived_ref_pilot_bitrix_mappings'))) AS ready`;
   if (!state?.ready) throw Error('Promotion archive schema constraints unavailable');
  } catch {
   await this.$disconnect();
   throw Error('Synthetic promotion archive schema unavailable; apply update 018');
  }
 }
 private async requireManagedTimelineSchema() {
  try {
   const [managed]=await this.$queryRaw<{owned:boolean}[]>`SELECT EXISTS(SELECT 1 FROM saures_pilot.meta WHERE key LIKE 'owned-local-demo:%') AS owned`;
   // Legacy disposable CI schemas use the pinned bare release schema. The R31
   // timeline is qualified only for the fresh managed contour with update 019.
   if(!managed?.owned)return;
   await this.$queryRaw`SELECT id,client_id,author_id,occurred_at,body,request_key FROM saures_pilot.pilot_client_timeline_comments LIMIT 0`;
   const [state]=await this.$queryRaw<{ready:boolean}[]>`SELECT
    (SELECT count(*)=6 FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_client_timeline_comments'::regclass AND convalidated AND conname IN ('pilot_client_timeline_comments_pkey','pilot_client_timeline_comments_client_fk','pilot_client_timeline_comments_author_fk','pilot_client_timeline_comments_body_check','pilot_client_timeline_comments_key_check','pilot_client_timeline_comments_request_unique'))
    AND (SELECT count(*)=2 FROM pg_catalog.pg_constraint WHERE conrelid='saures_pilot.pilot_client_timeline_comments'::regclass AND contype='f' AND confdeltype='r' AND conname IN ('pilot_client_timeline_comments_client_fk','pilot_client_timeline_comments_author_fk'))
    AND (SELECT count(*)=1 FROM information_schema.columns WHERE table_schema='saures_pilot' AND table_name='pilot_client_timeline_comments' AND column_name='id' AND data_type='bigint' AND is_identity='YES' AND identity_generation='ALWAYS')
    AND (SELECT count(*)=2 FROM pg_catalog.pg_trigger WHERE tgrelid='saures_pilot.pilot_client_timeline_comments'::regclass AND tgfoid='saures_pilot.r31_timeline_comment_immutable()'::regprocedure AND NOT tgisinternal AND tgenabled IN ('O','A') AND tgname IN ('pilot_client_timeline_comments_immutable','pilot_client_timeline_comments_no_truncate'))
    AND EXISTS(SELECT 1 FROM pg_catalog.pg_index WHERE indrelid='saures_pilot.pilot_client_timeline_comments'::regclass AND indexrelid='saures_pilot.pilot_client_timeline_comments_client_at'::regclass AND indisvalid) AS ready`;
   if(!state?.ready)throw Error('Timeline comments schema constraints unavailable');
  }catch{await this.$disconnect();throw Error('Managed synthetic timeline schema unavailable; fresh R31 update 019 required');}
 }
 async onModuleInit(){requireDemo();await this.$connect();const mode=await this.meta.findUnique({where:{key:'mode'}});if(mode?.value!=='demo'){await this.$disconnect();throw Error('Only synthetic demo data allowed')}try{await this.requireAuthRestoreFence()}catch(error){await this.$disconnect();throw error}await this.pilotCredential.count();await this.lead.count();await this.quote.count();await this.partnerCredential.count();await this.partnerAssignment.count();await this.serviceTicket.count();await this.serviceRma.count();await this.call.count();await this.analyticsPlan.count();await this.pilotCallResult.count();try{await this.$queryRaw`SELECT call_id,audio_sha256,audio_mime,audio_bytes,call_duration,call_revision,owner_id,client_id,requested_by,requested_at,status FROM saures_pilot.pilot_speechkit_jobs LIMIT 0`;}catch{await this.$disconnect();throw Error('Synthetic SpeechKit preparation schema unavailable; apply update 008')}await this.requireCommunicationStaging();await this.requireUnknownReviews();await this.requireCustomFields();await this.requireCustomFieldNumberVisibility();await this.requirePipelineConfiguration();await this.requireCustomFieldFences();await this.requireIntegrationSettings();await this.requireCatalogPrices();await this.requireDealItemsCatalogDrafts();await this.requirePromotionArchive();await this.requireManagedTimelineSchema();await this.customerAccount.count();await this.customerSession.count();await this.integrationEvent.count();await this.integrationAttempt.count();await this.unfMapping.count();await this.unfProductSnapshot.count();await this.unfFinanceSnapshot.count();await this.bitrixMapping.count();await this.bitrixOrderSnapshot.count();await this.cloudMapping.count();await this.cloudTelemetry.count();await this.cloudEvent.count();await this.telephonyMapping.count();await this.telephonyCall.count();await this.mailMapping.count();await this.mailMessage.count();await this.mailDraft.count();await this.messengerMapping.count();await this.messengerMessage.count();await this.messengerDraft.count();await this.cdekQuote.count();await this.cdekShipment.count();await this.cdekShipmentEvent.count();await this.aiReview.count();await this.clientContact.count();await this.clientRequisite.count();await this.internalAction.count();}
 async onModuleDestroy(){await this.$disconnect()}
}
