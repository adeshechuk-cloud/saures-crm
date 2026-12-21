"""Read-only export of a deliberately limited demo subset into PostgreSQL SQL."""
import argparse, json, sqlite3, os, hashlib, shutil, tempfile
from pathlib import Path
from contextlib import closing
from integrity import violations, postgres_assertions
# Target-only runtime state: the legacy SQLite source has no recognition jobs.
# This table is initialized empty by schema.sql, never reconstructed from calls.
TARGET_ONLY_TABLES = frozenset({'pilot_speechkit_jobs'})
TABLES = {
 'meta': ('key','value'),
 'users': ('id','name','role','active'),
 'clients': ('id','name','kind','city','status','owner_id','merged_into'),
 'products': ('id','sku','name','category','retail','dealer','stock','active','description','created','updated'),
 'orders': ('id','client_id','owner_id','source','external_id','status','payment','shipping','delivery_fee','total','created','address','delivery_method','notes','updated'),
 'tasks': ('id','title','client_id','owner_id','due','status','created','updated','notes'),
 'order_items': ('id','order_id','product_id','sku','name','quantity','unit_price','discount_bp','line_total'),
 'leads': ('id','client_id','owner_id','title','pipeline','source','need','status','reason','created','updated'),
 'deals': ('id','client_id','owner_id','lead_id','title','pipeline','stage','need','amount','probability','next_action','next_due','reason','created','updated'),
 'deal_tasks': ('deal_id','task_id'),
 'quotes': ('id','deal_id','version','client_snapshot','title','tier','total','valid_until','terms','status','order_id','owner_id','created','updated'),
 'quote_items': ('id','quote_id','product_id','sku','name','quantity','unit_price','discount_bp','line_total'),
 'sales_drafts': ('id','deal_id','channel','subject','body','owner_id','created','updated'),
 'dealers': ('id', 'client_id', 'work', 'discount', 'on_site', 'status', 'notes', 'created', 'updated'),
 'partner_users': ('id', 'dealer_id', 'name', 'role', 'active'),
 'partner_requests': ('id', 'client_id', 'owner_id', 'title', 'kind', 'address', 'need', 'status', 'created', 'updated'),
 'partner_assignments': ('id', 'request_id', 'dealer_id', 'installer_id', 'status', 'active', 'assigned', 'accept_due', 'contact_due', 'accepted', 'contacted', 'visit', 'reason', 'updated'),
 'partner_history': ('id', 'request_id', 'assignment_id', 'actor', 'status', 'note', 'created'),
 'partner_reports': ('id', 'assignment_id', 'version', 'author_id', 'work', 'serials', 'equipment_cost', 'labor_cost', 'result', 'created'),
 'service_objects': ('id', 'client_id', 'name', 'address', 'kind', 'notes', 'created', 'updated'),
 'service_devices': ('id', 'client_id', 'object_id', 'product_id', 'serial', 'model', 'revision', 'firmware', 'batch', 'installed', 'notes', 'created', 'updated'),
 'service_tickets': ('id', 'client_id', 'object_id', 'device_id', 'owner_id', 'call_id', 'title', 'description', 'category', 'priority', 'status', 'first_due', 'first_response', 'resolution', 'created', 'updated'),
 'service_history': ('id', 'ticket_id', 'actor_id', 'action', 'note', 'created'),
 'service_visits': ('ticket_id', 'request_id'),
 'service_rma': ('id', 'ticket_id', 'device_id', 'owner_id', 'status', 'warranty', 'diagnosis', 'decision', 'replacement_id', 'created', 'updated'),
 'service_rma_history': ('id', 'rma_id', 'actor_id', 'status', 'note', 'created'),
 'calls': ('id','provider','external_id','direction','outcome','occurred','duration','owner_id','client_id','transcript','transcript_source','status','revision','created','updated'),
 'call_drafts': ('id','call_id','channel','subject','body','created','updated'),
 'analytics_plans': ('month','target','actor_id','updated'),
 'service_knowledge': ('id', 'title', 'category', 'body', 'author_id', 'published', 'created', 'updated'),
 'audit': ('id', 'user_id', 'action', 'entity', 'entity_id', 'detail', 'created'),
 'order_history': ('id', 'order_id', 'actor_id', 'action', 'detail', 'created'),
 'interactions': ('id', 'client_id', 'kind', 'subject', 'notes', 'occurred', 'author_id', 'created', 'updated'),
 'client_merges': ('id', 'source_id', 'target_id', 'snapshot', 'actor_id', 'created'),
 'local_projects': ('id', 'client_id', 'title', 'direction', 'stage', 'sites', 'target_date', 'notes', 'revision', 'created', 'updated'),
 'local_project_deals': ('project_id', 'deal_id'),
 'local_training_events': ('id', 'title', 'event_date', 'place', 'capacity', 'status', 'revision', 'created', 'updated'),
 'local_training_people': ('id', 'event_id', 'dealer_id', 'name', 'name_key', 'position', 'status', 'completion', 'revision', 'created', 'updated'),
 'local_price_columns': ('product_id', 'col1', 'col2', 'col3', 'revision'),
 'local_dealer_terms': ('client_id', 'column_no', 'revision'),
 'local_dealer_prices': ('client_id', 'product_id', 'price', 'revision'),
 'partner_photos': ('id', 'report_id', 'mime', 'content'),
 'call_audio': ('call_id', 'mime', 'sha256', 'content'),
 'exchange_events': ('id', 'event_key', 'body_hash', 'payload', 'status', 'error', 'order_id', 'attempts', 'created', 'updated'),
 'unf_links': ('kind', 'local_id', 'external_id', 'revision'),
 'unf_commands': ('id', 'order_id', 'kind', 'payload', 'status', 'result', 'error', 'attempts', 'created', 'updated'),
 'unf_events': ('id', 'event_key', 'digest', 'status', 'error', 'created', 'updated'),
 'unf_finance': ('order_id', 'invoice_number', 'paid', 'realized', 'updated'),
 'unf_demo_seq': ('id', 'kind'),
 'local_notification_reads': ('user_id', 'kind', 'source_id', 'revision', 'read_at'),
 'local_quote_revisions': ('source_id', 'new_id', 'request_hash', 'created'),
 'client_accounts': ('id', 'client_id', 'active'),
 'customer_ticket_receipts': ('account_id', 'request_key', 'payload_hash', 'ticket_id', 'created'),
 'legacy_client_details': ('id', 'country', 'region', 'address', 'phone', 'email', 'inn', 'kpp', 'messenger', 'website', 'source', 'notes', 'created', 'updated'),
 'legacy_dealer_details': ('id', 'messenger', 'website'),
 'legacy_call_details': ('id', 'phone', 'phone_key', 'proposal', 'result'),
}
ARCHIVE_SOURCES = {
 'legacy_client_details': 'clients',
 'legacy_dealer_details': 'dealers',
 'legacy_call_details': 'calls',
}

def source_columns():
    columns={}
    for target,fields in TABLES.items():
        columns.setdefault(ARCHIVE_SOURCES.get(target,target),set()).update(fields)
    return columns

ORDER_KEYS = {
 'deal_tasks': 'deal_id,task_id',
 'service_visits': 'ticket_id',
 'analytics_plans': 'month',
 'call_audio': 'call_id',
 'customer_ticket_receipts': 'account_id,request_key',
 'local_project_deals': 'project_id,deal_id',
 'local_price_columns': 'product_id',
 'local_dealer_terms': 'client_id',
 'local_dealer_prices': 'client_id,product_id',
 'unf_links': 'kind,local_id',
 'unf_finance': 'order_id',
 'local_notification_reads': 'user_id,kind,source_id',
 'local_quote_revisions': 'source_id',
}

def literal(value):
    if value is None: return 'NULL'
    if type(value) is int: return str(value)
    if isinstance(value,str):
        if '\x00' in value: raise ValueError('PostgreSQL text cannot contain NUL')
        return "convert_from(decode('" + value.encode('utf-8').hex() + "','hex'),'UTF8')"
    if isinstance(value, bytes): return "decode('" + value.hex() + "','hex')"
    raise ValueError('Unsupported value type')
def verify_media(table, record):
    record_id, _, mime_or_digest, content=record
    if type(record_id) is not int or not isinstance(content, bytes):
        raise ValueError('Invalid attachment record')
    digest=hashlib.sha256(content).hexdigest()
    if table=='call_audio':
        if not 0<len(content)<=15*1024*1024 or mime_or_digest!=digest:
            raise ValueError('Invalid call audio size or checksum')
        key='call_id'
    else:
        signatures={'image/jpeg':b'\xff\xd8\xff','image/png':b'\x89PNG\r\n\x1a\n'}
        prefix=signatures.get(mime_or_digest)
        if prefix is None or not 0<len(content)<=1048576 or not content.startswith(prefix):
            raise ValueError('Invalid partner photo format or size')
        key='id'
    return (
        f"DO $$ BEGIN IF (SELECT encode(pg_catalog.sha256(content),'hex') FROM saures_pilot.{table} "
        f"WHERE {key}={record_id}) IS DISTINCT FROM '{digest}' "
        "THEN RAISE EXCEPTION 'Attachment checksum mismatch'; END IF; END $$;"
    )

def export(source, output):
    source=Path(source).resolve(strict=True); output=Path(output).resolve()
    if output.exists(): raise FileExistsError(output)
    digest=hashlib.sha256()
    with tempfile.TemporaryFile() as staging, closing(sqlite3.connect(source.as_uri()+'?mode=ro', uri=True)) as c:
        def write(statement):
            data=(statement+'\n').encode('utf-8')
            digest.update(data)
            staging.write(data)

        c.execute('PRAGMA query_only=ON'); c.execute('BEGIN')
        if c.execute("SELECT value FROM meta WHERE key='mode'").fetchone()!=('demo',):
            raise ValueError('Only a synthetic demo database is supported')
        if c.execute('PRAGMA integrity_check').fetchall()!=[('ok',)] or c.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('Source database failed integrity checks')
        bad=violations(c)
        if bad: raise ValueError('Semantic integrity: '+json.dumps(bad,sort_keys=True))
        write('BEGIN;')
        write(Path(__file__).with_name('schema.sql').read_text(encoding='utf-8'))
        counts={}
        for table,cols in TABLES.items():
            fields=','.join(cols)
            query=f'SELECT {fields} FROM {ARCHIVE_SOURCES.get(table,table)}' + (" WHERE key='mode'" if table=='meta' else ' ORDER BY '+ORDER_KEYS.get(table, 'id'))
            counts[table]=0
            for record in c.execute(query):
                if table in ('partner_photos','call_audio'):
                    media_check=verify_media(table,record)
                write(f'INSERT INTO saures_pilot.{table} ({fields}) VALUES ('+','.join(map(literal,record))+');')
                if table in ('partner_photos','call_audio'):
                    write(media_check)
                counts[table]+=1
        totals=dict(zip(('order_total_kopecks','delivery_kopecks'),c.execute('SELECT coalesce(sum(total),0),coalesce(sum(delivery_fee),0) FROM orders').fetchone()))
        totals['item_total_kopecks']=c.execute('SELECT coalesce(sum(line_total),0) FROM order_items').fetchone()[0]
        totals['quote_total_kopecks']=c.execute('SELECT coalesce(sum(total),0) FROM quotes').fetchone()[0]
        totals['quote_item_total_kopecks']=c.execute('SELECT coalesce(sum(line_total),0) FROM quote_items').fetchone()[0]
        checks=[f'(SELECT count(*) FROM saures_pilot.{t}) <> {n}' for t,n in counts.items()]
        checks += [f'(SELECT coalesce(sum({col}),0) FROM saures_pilot.{tab}) <> {totals[key]}' for tab,col,key in [('orders','total','order_total_kopecks'),('orders','delivery_fee','delivery_kopecks'),('order_items','line_total','item_total_kopecks'),('quotes','total','quote_total_kopecks'),('quote_items','line_total','quote_item_total_kopecks')]]
        write('DO $$ BEGIN IF '+' OR '.join(checks)+" THEN RAISE EXCEPTION 'Migration reconciliation failed'; END IF; END $$;")
        for statement in postgres_assertions():
            write(statement)
        write('COMMIT;')
        staging.seek(0)
        fd=os.open(output,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        try:
            with os.fdopen(fd,'wb') as destination:
                shutil.copyfileobj(staging,destination)
        except BaseException:
            output.unlink(missing_ok=True)
            raise
    return {'mode':'demo','counts':counts,'totals':totals,'sha256':digest.hexdigest()}

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('source');p.add_argument('output');a=p.parse_args()
    print(json.dumps(export(a.source,a.output),ensure_ascii=False,indent=2))
