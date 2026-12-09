"""1C UNF normalized demo protocol. No network or real accounting operations."""
import json, hashlib, re
TABLES={'client':'clients','product':'products','order':'orders'}

def migrate(c):
 c.executescript('''
 CREATE TABLE IF NOT EXISTS unf_links(kind TEXT NOT NULL CHECK(kind IN ('client','product','order')),local_id INTEGER NOT NULL,external_id TEXT NOT NULL,revision INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(kind,local_id),UNIQUE(kind,external_id));
 CREATE TABLE IF NOT EXISTS unf_commands(id INTEGER PRIMARY KEY,order_id INTEGER NOT NULL REFERENCES orders(id),kind TEXT NOT NULL CHECK(kind IN ('export_order','invoice')),payload TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending',result TEXT NOT NULL DEFAULT '',error TEXT NOT NULL DEFAULT '',attempts INTEGER NOT NULL DEFAULT 0,created TEXT NOT NULL,updated TEXT NOT NULL,UNIQUE(order_id,kind));
 CREATE TABLE IF NOT EXISTS unf_events(id INTEGER PRIMARY KEY,event_key TEXT NOT NULL UNIQUE,digest TEXT NOT NULL,status TEXT NOT NULL,error TEXT NOT NULL DEFAULT '',created TEXT NOT NULL,updated TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS unf_finance(order_id INTEGER PRIMARY KEY REFERENCES orders(id),invoice_number TEXT NOT NULL DEFAULT '',paid INTEGER NOT NULL DEFAULT 0,realized INTEGER NOT NULL DEFAULT 0,updated TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS unf_demo_seq(id INTEGER PRIMARY KEY AUTOINCREMENT,kind TEXT NOT NULL);
 ''')

def dispatch(h,c,u,path,method,p,core):
 if not path.startswith('/api/v1/unf/'):return False
 R=core.require; row=core.row; rows=core.rows; val=core.val; integer=core.integer
 R(u['role']=='admin',403,'Только администратор');R(row(c,'SELECT value FROM meta WHERE key="mode"')['value']=='demo',403,'Адаптер доступен только в демобазе')
 def reply(x,status=200):c.commit();h.send(status,x);return True
 def number(d,k,limit=10**13):
  x=d.get(k);R(type(x)==int and 0<=x<=limit,400,'Некорректное число: '+k);return x
 def local(kind,lid):
  R(kind in TABLES,400,'Неизвестный тип');x=row(c,'SELECT * FROM '+TABLES[kind]+' WHERE id=?',(lid,));R(x and (kind!='client' or not x['merged_into']),404,'Запись не найдена');return x
 def link(kind,lid):return row(c,'SELECT * FROM unf_links WHERE kind=? AND local_id=?',(kind,lid))
 def bind(kind,lid,ext):
  local(kind,lid);R(ext,400,'Укажите внешний ID');old=link(kind,lid);other=row(c,'SELECT * FROM unf_links WHERE kind=? AND external_id=?',(kind,ext));R((not old or old['external_id']==ext) and (not other or other['local_id']==lid),409,'Конфликт сопоставления');c.execute('INSERT OR IGNORE INTO unf_links(kind,local_id,external_id) VALUES(?,?,?)',(kind,lid,ext));return link(kind,lid)
 def log(action,lid,detail):core.audit(c,u['id'],action,'unf',lid,detail)
 if path=='/api/v1/unf/state' and method=='GET':
  return reply({'mode':'demo','links':rows(c,'SELECT * FROM unf_links ORDER BY kind,local_id'),'commands':rows(c,'SELECT * FROM unf_commands ORDER BY id DESC'),'events':rows(c,'SELECT * FROM unf_events ORDER BY id DESC'),'finance':rows(c,'SELECT f.*,o.total FROM unf_finance f JOIN orders o ON o.id=f.order_id ORDER BY order_id DESC'),'summary':row(c,'SELECT coalesce(sum(paid),0) AS paid,coalesce(sum(realized),0) AS realized FROM unf_finance')})
 R(method=='POST',405,'Метод не поддерживается');d=h.body();c.execute('BEGIN IMMEDIATE')
 if path=='/api/v1/unf/link':
  kind=val(d,'kind',20);lid=integer(d.get('local_id'));x=bind(kind,lid,val(d,'external_id',120));log('link',lid,{'kind':kind});return reply(x)
 if path=='/api/v1/unf/queue':
  oid=integer(d.get('order_id'));kind=core.enum(val(d,'kind',30),['export_order','invoice']);o=local('order',oid);R(o['status']!='Отменён',409,'Заказ отменён');existing=row(c,'SELECT * FROM unf_commands WHERE order_id=? AND kind=?',(oid,kind))
  if existing:return reply(existing)
  if kind=='export_order':
   R(o['source']=='manual',409,'Заказы сайта и демонстрационные заказы нельзя повторно создавать в 1С: сопоставьте существующий документ');R(not link('order',oid),409,'Заказ уже сопоставлен');cl=link('client',o['client_id']);R(cl,409,'Сначала сопоставьте контрагента');items=rows(c,'SELECT * FROM order_items WHERE order_id=? ORDER BY id',(oid,));out=[]
   for i in items:
    pr=link('product',i['product_id']);R(pr,409,'Сначала сопоставьте товар '+i['sku']);out.append({**i,'external_product_id':pr['external_id']})
   payload={'crm_order_id':oid,'external_client_id':cl['external_id'],'total':o['total'],'delivery_fee':o['delivery_fee'],'items':out}
  else:
   ln=link('order',oid);R(ln,409,'Сначала сопоставьте заказ с 1С');payload={'crm_order_id':oid,'external_order_id':ln['external_id'],'total':o['total']}
  q=c.execute('INSERT INTO unf_commands(order_id,kind,payload,created,updated) VALUES(?,?,?,?,?)',(oid,kind,json.dumps(payload,ensure_ascii=False),core.now(),core.now())).lastrowid;log('queue',oid,{'kind':kind});return reply(row(c,'SELECT * FROM unf_commands WHERE id=?',(q,)),201)
 if path=='/api/v1/unf/process':
  qid=integer(d.get('command_id'));q=row(c,'SELECT * FROM unf_commands WHERE id=?',(qid,));R(q,404,'Команда не найдена')
  if q['status']=='done':return reply(q)
  oid=q['order_id'];o=local('order',oid);c.execute('UPDATE unf_commands SET attempts=attempts+1 WHERE id=?',(qid,));c.execute('SAVEPOINT unf_apply')
  try:
   R(o['status']!='Отменён',409,'Заказ отменён');payload=json.loads(q['payload'])
   if q['kind']=='export_order':
    R(not link('order',oid),409,'Заказ уже сопоставлен; требуется сверка');seq=c.execute('INSERT INTO unf_demo_seq(kind) VALUES("order")').lastrowid;result={'external_order_id':'SIM-ORDER-'+str(seq)};bind('order',oid,result['external_order_id'])
   else:
    ln=link('order',oid);R(ln and ln['external_id']==payload['external_order_id'],409,'Сопоставление изменилось');f=row(c,'SELECT * FROM unf_finance WHERE order_id=?',(oid,));R(not f or not f['invoice_number'],409,'Счёт уже существует; требуется сверка');seq=c.execute('INSERT INTO unf_demo_seq(kind) VALUES("invoice")').lastrowid;result={'invoice_number':'SIM-INVOICE-'+str(seq)};c.execute('INSERT INTO unf_finance(order_id,invoice_number,updated) VALUES(?,?,?) ON CONFLICT(order_id) DO UPDATE SET invoice_number=excluded.invoice_number,updated=excluded.updated',(oid,result['invoice_number'],core.now()))
   c.execute('RELEASE unf_apply');c.execute('UPDATE unf_commands SET status="done",result=?,error="",updated=? WHERE id=?',(json.dumps(result),core.now(),qid));log('process',oid,result);return reply(row(c,'SELECT * FROM unf_commands WHERE id=?',(qid,)))
  except core.APIError as e:
   c.execute('ROLLBACK TO unf_apply');c.execute('RELEASE unf_apply');c.execute('UPDATE unf_commands SET status="error",error=?,updated=? WHERE id=?',(e.message,core.now(),qid));return reply({'error':e.message,'command_id':qid},e.status)
 if path=='/api/v1/unf/event':
  key=val(d,'event_key',120);kind=core.enum(val(d,'kind',20),['product','order']);ext=val(d,'external_id',120);rev=number(d,'revision');R(key and ext and rev>0,400,'Укажите ID и положительную версию');digest=hashlib.sha256(json.dumps(d,sort_keys=True,ensure_ascii=False).encode()).hexdigest();prev=row(c,'SELECT * FROM unf_events WHERE event_key=?',(key,));R(not prev or prev['digest']==digest,409,'Ключ события уже использован для других данных')
  if prev and prev['status'] in ('done','stale'):return reply({'status':prev['status'],'duplicate':True})
  if not prev:c.execute('INSERT INTO unf_events(event_key,digest,status,created,updated) VALUES(?,?,?,?,?)',(key,digest,'pending',core.now(),core.now()))
  c.execute('SAVEPOINT unf_event_apply')
  try:
   ln=row(c,'SELECT * FROM unf_links WHERE kind=? AND external_id=?',(kind,ext));R(ln,409,'Нет сопоставления внешнего ID');lid=ln['local_id'];o=local(kind,lid)
   if rev<=ln['revision']:status='stale'
   else:
    if kind=='product':
     x={k:number(d,k,1000000000) for k in ('retail','dealer','stock')};core.save(c,'products',x,lid)
    else:
     paid=number(d,'paid');realized=number(d,'realized');R(paid<=o['total'] and realized<=o['total'],400,'Сумма превышает заказ');inv=val(d,'invoice_number',120);f=row(c,'SELECT * FROM unf_finance WHERE order_id=?',(lid,));R(not f or not f['invoice_number'] or not inv or f['invoice_number']==inv,409,'Номер счёта отличается');inv=inv or (f['invoice_number'] if f else '');c.execute('INSERT INTO unf_finance(order_id,invoice_number,paid,realized,updated) VALUES(?,?,?,?,?) ON CONFLICT(order_id) DO UPDATE SET invoice_number=excluded.invoice_number,paid=excluded.paid,realized=excluded.realized,updated=excluded.updated',(lid,inv,paid,realized,core.now()));core.save(c,'orders',{'payment':'Оплачен' if paid==o['total'] and paid>0 else 'Частично оплачен' if paid else 'Не оплачен'},lid)
    c.execute('UPDATE unf_links SET revision=? WHERE kind=? AND local_id=?',(rev,kind,lid));log('event',lid,{'kind':kind,'revision':rev});status='done'
   c.execute('RELEASE unf_event_apply');c.execute('UPDATE unf_events SET status=?,error="",updated=? WHERE event_key=?',(status,core.now(),key));return reply({'status':status,'duplicate':False})
  except core.APIError as e:
   c.execute('ROLLBACK TO unf_event_apply');c.execute('RELEASE unf_event_apply');c.execute('UPDATE unf_events SET status="error",error=?,updated=? WHERE event_key=?',(e.message,core.now(),key));return reply({'error':e.message},e.status)
 R(False,404,'Маршрут не найден')
