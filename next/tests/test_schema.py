"""Static check of the simple SQL/Prisma declarations used by this pilot.
Not a substitute for Prisma validation or execution on PostgreSQL.
"""
import re, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
# These durable runtime-only tables are accessed by parameterized raw SQL.
# Explicit column inventory prevents an unchecked exclusion from ORM parity.
RAW_SQL_TABLES = {
    'pilot_catalog_product_promotion_archives': {'promotion_id','actor_id','request_id','request_hash','archive_hash','product_snapshot','archived_at'},
    'pilot_deal_item_sets': {'deal_id','revision','total_minor','managed','actor_id','updated_at'},
    'pilot_deal_items': {'id','deal_id','kind','product_id','column_id','snapshot','unit_minor','quantity','discount_bp','override_unit_minor','override_reason','line_total_minor','active','created_by','created_at','updated_at'},
    'pilot_deal_item_history': {'id','deal_id','item_id','action','before_state','after_state','actor_id','set_revision','created_at'},
    'pilot_catalog_product_draft_batches': {'id','actor_id','request_id','request_hash','plan_hash','source_label','source_date','candidate_count','ignored_existing_rows','candidates','created_at'},
    'pilot_catalog_product_draft_promotions': {'id','draft_id','candidate_sku','actor_id','request_id','request_hash','product_id','price_batch_id','created_at'},
    'pilot_catalog_price_columns': {'id','code','label','currency','vat_mode','vat_rate','active','revision'},
    'pilot_catalog_import_batches': {'id','actor_id','request_id','request_hash','plan_hash','source_label','source_date','changed_count','status','revision','created_at','rolled_back_at','rolled_back_by'},
    'pilot_catalog_prices': {'product_id','column_id','amount','effective_date','source_kind','source_label','source_column','last_batch_id','revision','updated_by','updated_at'},
    'pilot_catalog_price_history': {'id','product_id','column_id','action','before_value','after_value','column_revision','column_label','currency','vat_mode','vat_rate','actor_id','batch_id','created_at'},
    'pilot_integration_accounts': {'id','provider','account_key','label','settings','active','enabled_requested','revision','checked_revision','checked_at','check_state'},
    'pilot_integration_account_staff': {'account_id','user_id'},
    'pilot_integration_account_secrets': {'account_id','slot','key_id','wrap_nonce','wrapped_dek','wrap_tag','data_nonce','ciphertext','data_tag'},
    'pilot_custom_field_fences': {'entity','revision'},
    'pilot_lead_pipelines': {'pipeline_key','label','sort_order','active','is_default','revision','default_deal_pipeline_key'},
    'pilot_deal_pipelines': {'pipeline_key','label','sort_order','active','is_default','revision'},
    'pilot_lead_pipeline_stages': {'id','pipeline_key','semantic','label','color','sort_order','active','legacy','revision'},
    'pilot_deal_pipeline_stages': {'id','pipeline_key','semantic','label','color','sort_order','active','legacy','revision'},
    'pilot_lead_stage_history': {'id','record_id','from_stage_id','to_stage_id','actor_id','action','created'},
    'pilot_deal_stage_history': {'id','record_id','from_stage_id','to_stage_id','actor_id','action','created'},
    'pilot_task_assignment_requests': {'actor_id','request_id','request_sha256','task_id','result_snapshot'},
    'pilot_custom_field_definitions': {'id','entity','code','label','field_type','required','sort_order','options','active','revision','visible'},
    'pilot_custom_field_values': {'definition_id','entity','entity_id','field_type','client_id','contact_id','lead_id','deal_id','value','revision'},
    'pilot_mail_unknown_reviews': {'message_id','actor_id','reason','reviewed_at'},
    'pilot_messenger_send_preparations': {'message_id','draft_revision','channel','owner_id','client_id','account_alias','chat_alias','body','snapshot_sha256','request_id','prepared_by','prepared_at','status','claim_token','fixture_id','fixture_sha256','claimed_by','claimed_at','claim_expires_at','outcome_at'},
    'pilot_messenger_unknown_reviews': {'message_id','request_id','decision','reason','reviewed_by','reviewed_at'},
    'pilot_speechkit_unknown_reviews': {'call_id','run_id','call_revision','actor_id','reason','reviewed_at'},
    'pilot_mail_imap_cursors': {'mailbox_alias','owner_id','uidvalidity','last_uid','revision','updated_at','previous_last_uid','batch_sha256'},
    'pilot_mail_imap_receipts': {'mailbox_alias','uidvalidity','uid','disposition','raw_sha256','payload_sha256','message_id'},
    'pilot_mail_send_preparations': {'message_id','draft_revision','owner_id','client_id','mailbox_alias','sender_alias','subject','body','snapshot_sha256','request_id','prepared_by','prepared_at','status','claim_token','wire_sha256','claimed_at','claim_expires_at','outcome_at'},
    'pilot_provider_inbound_entities': {'provider','account_id','entity_key','payload_hash','binding_hash','external_id','owner_id','client_id','messenger_message_id','call_id','created_at'},
    'pilot_provider_inbound_receipts': {'provider','account_id','event_key','entity_key','received_by','received_at'},
    'pilot_speechkit_runs': {'call_id','claim_token','claimed_by','mode','status','operation_id','result_text','result_sha256','claimed_at','updated_at'},
}

def columns(sql):
    out={}
    for match in re.finditer(r'CREATE TABLE (?:saures_pilot\.)?(\w+)\s*\(',sql,re.I):
        start=match.end(); level=1; quote=False; cur=''; parts=[]
        for ch in sql[start:]:
            if ch=="'":quote=not quote
            if not quote:
                if ch=='(':level+=1
                elif ch==')':level-=1
                if level==0:parts.append(cur);break
                if level==1 and ch==',':parts.append(cur);cur='';continue
            cur+=ch
        tab=out.setdefault(match.group(1),{})
        for part in parts:
            m=re.match(r'\s*(\w+)\s+(bigint|text|timestamptz|bytea|uuid|boolean|integer|jsonb|date)\b(.*)',part,re.I|re.S)
            if m:
                name,typ,tail=m.groups();tab[name]=(typ.lower(),not bool(re.search(r'NOT NULL|PRIMARY KEY',tail,re.I)))
    for table,name,typ in re.findall(r'ALTER TABLE (?:saures_pilot\.)?(\w+) ADD COLUMN (\w+) (bigint|text|timestamptz|bytea)\s*;',sql,re.I):
        if table in out: out[table][name]=(typ.lower(),True)
    # Composite PK columns are not nullable (all are explicitly NOT NULL here).
    return out

def prisma_fields(text):
    out={}; types={'BigInt':'bigint','String':'text','DateTime':'timestamptz','Bytes':'bytea'}
    for model,body in re.findall(r'model (\w+)\s*\{(.*?)\}',text,re.S):
        table=re.search(r'@@map\("(\w+)"\)',body).group(1)
        out[table]={name:(types[typ],nullable=='?') for name,typ,nullable in re.findall(r'^\s*(\w+)\s+(BigInt|String|DateTime|Bytes)(\?)?(?:\s|$)',body,re.M)}
    return out
class Schema(unittest.TestCase):
    def test_sql_prisma_tables_and_fields(self):
        sql=(ROOT/'migration/schema.sql').read_text(encoding='utf-8')+(ROOT/'migration/core.sql').read_text(encoding='utf-8')
        p=prisma_fields((ROOT/'packages/database/schema.prisma').read_text(encoding='utf-8'))
        s=columns(sql)
        for table in ('leads','deals'):
            self.assertRegex(sql,rf'ALTER TABLE (?:saures_pilot\.)?{table} ADD COLUMN pipeline_stage_id bigint')
            self.assertRegex(sql,rf'ALTER TABLE (?:saures_pilot\.)?{table} ALTER COLUMN pipeline_stage_id SET NOT NULL')
            s[table]['pipeline_stage_id']=('bigint',False)
        self.assertFalse(set(p)&set(RAW_SQL_TABLES))
        self.assertEqual(set(p)|set(RAW_SQL_TABLES),set(s))
        for t in p:
            with self.subTest(table=t):self.assertEqual(p[t],s[t])
        upgrade=columns((ROOT/'migration/updates/009_communication_staging.sql').read_text(encoding='utf-8'))
        upgrade010=columns((ROOT/'migration/updates/010_communication_unknown_reviews.sql').read_text(encoding='utf-8'))
        self.assertFalse(set(upgrade)&set(upgrade010))
        upgrade.update(upgrade010)
        upgrade011=columns((ROOT/'migration/updates/011_custom_fields.sql').read_text(encoding='utf-8'))
        self.assertFalse(set(upgrade)&set(upgrade011))
        upgrade.update(upgrade011)
        upgrade012=(ROOT/'migration/updates/012_custom_field_number_visibility.sql').read_text(encoding='utf-8')
        self.assertRegex(upgrade012,r'ALTER TABLE saures_pilot\.pilot_custom_field_definitions ADD COLUMN visible boolean NOT NULL DEFAULT true;')
        upgrade['pilot_custom_field_definitions']['visible']=('boolean',False)
        for declaration in ('pilot_custom_field_definitions_field_type_check','pilot_custom_field_values_typed_value_check'):
            self.assertIn(declaration,upgrade012)
        self.assertIn("WHEN 'number' THEN",sql)
        upgrade013_sql=(ROOT/'migration/updates/013_pipeline_configuration_task_receipts.sql').read_text(encoding='utf-8')
        for table in ('leads','deals'):
            self.assertRegex(upgrade013_sql,rf'ALTER TABLE saures_pilot\.{table} ADD COLUMN pipeline_stage_id bigint;')
            self.assertRegex(upgrade013_sql,rf'ALTER TABLE saures_pilot\.{table} ALTER COLUMN pipeline_stage_id SET NOT NULL;')
        upgrade013=columns(upgrade013_sql)
        self.assertFalse(set(upgrade)&set(upgrade013))
        upgrade.update(upgrade013)
        upgrade014=columns((ROOT/'migration/updates/014_custom_field_fences.sql').read_text(encoding='utf-8'))
        self.assertFalse(set(upgrade)&set(upgrade014))
        upgrade.update(upgrade014)
        upgrade015=columns((ROOT/'migration/updates/015_integration_settings.sql').read_text(encoding='utf-8'))
        self.assertFalse(set(upgrade)&set(upgrade015))
        upgrade.update(upgrade015)
        upgrade016=columns((ROOT/'migration/updates/016_catalog_prices.sql').read_text(encoding='utf-8'))
        self.assertFalse(set(upgrade)&set(upgrade016))
        upgrade.update(upgrade016)
        upgrade017=columns((ROOT/'migration/updates/017_deal_items_catalog_drafts.sql').read_text(encoding='utf-8'))
        self.assertFalse(set(upgrade)&set(upgrade017))
        upgrade.update(upgrade017)
        upgrade018=columns((ROOT/'migration/updates/018_catalog_promotion_archive.sql').read_text(encoding='utf-8'))
        self.assertFalse(set(upgrade)&set(upgrade018))
        upgrade.update(upgrade018)
        self.assertEqual(set(upgrade),set(RAW_SQL_TABLES))
        for t,fields in RAW_SQL_TABLES.items():
            with self.subTest(table=t):
                self.assertEqual(fields,set(s[t]))
                self.assertEqual(upgrade[t],s[t])
    def test_export_fields_present(self):
        import sys
        sys.path.insert(0,str(ROOT/'migration'))
        from export_demo import TABLES, TARGET_ONLY_TABLES
        s=columns((ROOT/'migration/schema.sql').read_text(encoding='utf-8'))
        self.assertFalse(set(TABLES)&TARGET_ONLY_TABLES)
        self.assertEqual(set(TABLES)|TARGET_ONLY_TABLES,set(s))
        self.assertEqual(TARGET_ONLY_TABLES,{'pilot_speechkit_jobs'})
        for t,cols in TABLES.items():self.assertEqual(set(cols),set(s[t]),t)
if __name__=='__main__':unittest.main(verbosity=2)
