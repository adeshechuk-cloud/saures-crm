"""Read-only export of a deliberately limited demo subset into PostgreSQL SQL."""
import argparse, json, sqlite3, os, hashlib
from pathlib import Path
from contextlib import closing
from integrity import violations, postgres_assertions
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
}
ORDER_KEYS = {
 'deal_tasks': 'deal_id,task_id',
 'service_visits': 'ticket_id',
 'analytics_plans': 'month',
 'local_project_deals': 'project_id,deal_id',
 'local_price_columns': 'product_id',
 'local_dealer_terms': 'client_id',
 'local_dealer_prices': 'client_id,product_id',
}

def literal(value):
    if value is None: return 'NULL'
    if type(value) is int: return str(value)
    if isinstance(value,str):
        if '\x00' in value: raise ValueError('PostgreSQL text cannot contain NUL')
        return "convert_from(decode('" + value.encode('utf-8').hex() + "','hex'),'UTF8')"
    raise ValueError('Unsupported value type')
def export(source, output):
    source=Path(source).resolve(strict=True); output=Path(output).resolve()
    if output.exists(): raise FileExistsError(output)
    with closing(sqlite3.connect(source.as_uri()+'?mode=ro', uri=True)) as c:
        c.execute('PRAGMA query_only=ON'); c.execute('BEGIN')
        if c.execute("SELECT value FROM meta WHERE key='mode'").fetchone()!=('demo',):
            raise ValueError('Only a synthetic demo database is supported')
        if c.execute('PRAGMA integrity_check').fetchall()!=[('ok',)] or c.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('Source database failed integrity checks')
        bad=violations(c)
        if bad: raise ValueError('Semantic integrity: '+json.dumps(bad,sort_keys=True))
        counts={}; stmts=['BEGIN;',Path(__file__).with_name('schema.sql').read_text(encoding='utf-8')]
        for table,cols in TABLES.items():
            fields=','.join(cols)
            query=f'SELECT {fields} FROM {table}' + (" WHERE key='mode'" if table=='meta' else ' ORDER BY '+ORDER_KEYS.get(table, 'id'))
            records=c.execute(query).fetchall(); counts[table]=len(records)
            for record in records:
                stmts.append(f'INSERT INTO saures_pilot.{table} ({fields}) VALUES ('+','.join(map(literal,record))+');')
        totals=dict(zip(('order_total_kopecks','delivery_kopecks'),c.execute('SELECT coalesce(sum(total),0),coalesce(sum(delivery_fee),0) FROM orders').fetchone()))
        totals['item_total_kopecks']=c.execute('SELECT coalesce(sum(line_total),0) FROM order_items').fetchone()[0]
        totals['quote_total_kopecks']=c.execute('SELECT coalesce(sum(total),0) FROM quotes').fetchone()[0]
        totals['quote_item_total_kopecks']=c.execute('SELECT coalesce(sum(line_total),0) FROM quote_items').fetchone()[0]
        # Fail within the transaction if a count or aggregate differs.
        checks=[f'(SELECT count(*) FROM saures_pilot.{t}) <> {n}' for t,n in counts.items()]
        checks += [f'(SELECT coalesce(sum({col}),0) FROM saures_pilot.{tab}) <> {totals[key]}' for tab,col,key in [('orders','total','order_total_kopecks'),('orders','delivery_fee','delivery_kopecks'),('order_items','line_total','item_total_kopecks'),('quotes','total','quote_total_kopecks'),('quote_items','line_total','quote_item_total_kopecks')]]
        stmts+=['DO $$ BEGIN IF '+' OR '.join(checks)+" THEN RAISE EXCEPTION 'Migration reconciliation failed'; END IF; END $$;"]+postgres_assertions()+['COMMIT;']
        payload=('\n'.join(stmts)+'\n').encode('utf-8')
    # Exclusive creation; no accidental replacement of existing file.
    fd=os.open(output,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'wb') as f: f.write(payload)
    return {'mode':'demo','counts':counts,'totals':totals,'sha256':hashlib.sha256(payload).hexdigest()}
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('source');p.add_argument('output');a=p.parse_args()
    print(json.dumps(export(a.source,a.output),ensure_ascii=False,indent=2))
