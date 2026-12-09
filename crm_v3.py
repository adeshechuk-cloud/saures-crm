"""Local commerce alpha. All amounts are integer kopecks, RUB only."""
import json, hashlib, re
from urllib.parse import parse_qs
ORDER_STATES=['Новый','В обработке','Согласован','Комплектуется','Выполнен','Отменён']
PAY=['Не оплачен','Частично оплачен','Оплачен']
SHIP=['Не отправлен','Готов к отгрузке','Передан в доставку','Доставлен']

def migrate(c):
 c.executescript('''
 CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY,sku TEXT NOT NULL UNIQUE,name TEXT NOT NULL,category TEXT NOT NULL DEFAULT '',description TEXT NOT NULL DEFAULT '',retail INTEGER NOT NULL CHECK(retail>=0),dealer INTEGER NOT NULL CHECK(dealer>=0),stock INTEGER NOT NULL CHECK(stock>=0),active INTEGER NOT NULL DEFAULT 1,created TEXT NOT NULL,updated TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY,client_id INTEGER NOT NULL REFERENCES clients(id),owner_id INTEGER NOT NULL REFERENCES users(id),source TEXT NOT NULL DEFAULT 'manual',external_id TEXT, status TEXT NOT NULL,payment TEXT NOT NULL,shipping TEXT NOT NULL,address TEXT NOT NULL,delivery_method TEXT NOT NULL,delivery_fee INTEGER NOT NULL CHECK(delivery_fee>=0),total INTEGER NOT NULL CHECK(total>=0),notes TEXT NOT NULL,created TEXT NOT NULL,updated TEXT NOT NULL,UNIQUE(source,external_id));
 CREATE TABLE IF NOT EXISTS order_items(id INTEGER PRIMARY KEY,order_id INTEGER NOT NULL REFERENCES orders(id),product_id INTEGER NOT NULL REFERENCES products(id),sku TEXT NOT NULL,name TEXT NOT NULL,quantity INTEGER NOT NULL CHECK(quantity>0),unit_price INTEGER NOT NULL CHECK(unit_price>=0),discount_bp INTEGER NOT NULL CHECK(discount_bp BETWEEN 0 AND 10000),line_total INTEGER NOT NULL CHECK(line_total>=0));
 CREATE TABLE IF NOT EXISTS order_history(id INTEGER PRIMARY KEY,order_id INTEGER NOT NULL REFERENCES orders(id),actor_id INTEGER NOT NULL REFERENCES users(id),action TEXT NOT NULL,detail TEXT NOT NULL,created TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS exchange_events(id INTEGER PRIMARY KEY,event_key TEXT NOT NULL UNIQUE,body_hash TEXT NOT NULL,payload TEXT NOT NULL,status TEXT NOT NULL,error TEXT NOT NULL DEFAULT '',order_id INTEGER REFERENCES orders(id),attempts INTEGER NOT NULL DEFAULT 0,created TEXT NOT NULL,updated TEXT NOT NULL);
 CREATE INDEX IF NOT EXISTS orders_client ON orders(client_id);
 CREATE INDEX IF NOT EXISTS order_items_order ON order_items(order_id);
 ''')

def seed(c,core):
 if core.row(c,'SELECT value FROM meta WHERE key="commerce_seed"'):return
 for sku,name,category,price in [('DEMO-R1','SAURES R1','Контроллеры',6000),('DEMO-N1','SAURES N1','Контроллеры',6500),('DEMO-R5','SAURES R5','Контроллеры',15000),('DEMO-R7','SAURES R7','Контроллеры',8000),('DEMO-VOD','Водомерка','Контроллеры',3500),('DEMO-WM','Счётчик воды','Приборы учёта',1800),('DEMO-T','Датчик температуры','Датчики',1200),('DEMO-PS','Блок питания','Аксессуары',900)]:
  core.save(c,'products',dict(sku=sku,name=name,category=category,description='Условная демонстрационная позиция, не действующий прайс',retail=price*100,dealer=price*80,stock=40,active=1))
 # Existing demo database may contain archived customers or no seeded users.
 customers=core.rows(c,'SELECT id FROM clients WHERE merged_into IS NULL ORDER BY id LIMIT 24');owner=core.row(c,'SELECT id FROM users WHERE active=1 ORDER BY id LIMIT 1');products=core.rows(c,'SELECT * FROM products ORDER BY id')
 if owner:
  for i,cl in enumerate(customers):
   p=products[i%len(products)];qty=i%3+1;total=p['retail']*qty
   oid=core.save(c,'orders',dict(client_id=cl['id'],owner_id=owner['id'],source='demo',external_id=f'DEMO-{i+1}',status=ORDER_STATES[i%5],payment=PAY[i%3],shipping=SHIP[i%4],address='',delivery_method='Самовывоз',delivery_fee=0,total=total,notes='Синтетический заказ'))
   c.execute('INSERT INTO order_items(order_id,product_id,sku,name,quantity,unit_price,discount_bp,line_total) VALUES(?,?,?,?,?,?,?,?)',(oid,p['id'],p['sku'],p['name'],qty,p['retail'],0,total))
 c.execute('INSERT INTO meta VALUES("commerce_seed","1")')

def dispatch(h,c,u,path,method,p,core):
 R=core.require;row=core.row;rows=core.rows;val=core.val;save=core.save;integer=core.integer
 def reply(d,status=200):c.commit();h.send(status,d);return True
 def write():R(u['role'] in ('admin','manager'),403,'Недостаточно прав')
 def admin():R(u['role']=='admin',403,'Только администратор')
 def num(d,k,default=0,limit=1000000000):
  v=d.get(k,default);R(type(v)==int and 0<=v<=limit,400,'Некорректное число: '+k);return v
 def get_order(oid):
  x=row(c,'SELECT o.*,cl.name AS client_name FROM orders o JOIN clients cl ON cl.id=o.client_id WHERE o.id=?',(oid,));R(x,404,'Заказ не найден');core.check_owner(u,x['owner_id']);x['items']=rows(c,'SELECT * FROM order_items WHERE order_id=? ORDER BY id',(oid,));x['history']=rows(c,'SELECT * FROM order_history WHERE order_id=? ORDER BY id DESC',(oid,));return x
 def log(oid,action,detail):
  c.execute('INSERT INTO order_history(order_id,actor_id,action,detail,created) VALUES(?,?,?,?,?)',(oid,u['id'],action,json.dumps(detail,ensure_ascii=False),core.now()));core.audit(c,u['id'],action,'orders',oid,detail)
 def build(d,old=None,external=False):
  x={**(old or {}),**d};cid=integer(x.get('client_id'));core.accessible_client(c,u,cid);items=d.get('items');R(isinstance(items,list) and 1<=len(items)<=100,400,'Укажите от 1 до 100 позиций');tier=core.enum(val(d,'tier',20,'retail'),['retail','dealer']);out=[]
  for item in items:
   R(isinstance(item,dict),400,'Некорректная позиция');pid=integer(item.get('product_id'));pr=row(c,'SELECT * FROM products WHERE id=?',(pid,));R(pr and pr['active'],400,'Товар не найден или отключён');qty=num(item,'quantity',0,10000);R(qty>0,400,'Количество должно быть больше нуля');bp=num(item,'discount_bp',0,10000)
   # Explicit historical price only for authenticated demo import; manual orders use catalogue.
   price=num(item,'unit_price',pr[tier]) if external else pr[tier];line=(price*qty*(10000-bp)+5000)//10000;out.append((pid,pr['sku'],pr['name'],qty,price,bp,line))
  fee=num(x,'delivery_fee');total=sum(i[-1] for i in out)+fee;R(total<=10**13,400,'Слишком большая сумма');payload=dict(client_id=cid,owner_id=old['owner_id'] if old else u['id'],status=core.enum(val(x,'status',40,'Новый'),ORDER_STATES),payment=core.enum(val(x,'payment',40,PAY[0]),PAY),shipping=core.enum(val(x,'shipping',40,SHIP[0]),SHIP),address=val(x,'address',500),delivery_method=val(x,'delivery_method',100),delivery_fee=fee,total=total,notes=val(x,'notes',5000));return payload,out
 def create(d,source='manual',external_id=None):
  payload,items=build(d,external=source=='bitrix-demo');oid=save(c,'orders',dict(payload,source=source,external_id=external_id));c.executemany('INSERT INTO order_items(order_id,product_id,sku,name,quantity,unit_price,discount_bp,line_total) VALUES(?,?,?,?,?,?,?,?)',[(oid,*i) for i in items]);log(oid,'create',{'source':source});return oid
 m=re.fullmatch(r'/api/v1/products(?:/(\d+))?',path)
 if m:
  eid=int(m[1]) if m[1] else None
  if method=='GET':
   if eid:
    x=row(c,'SELECT * FROM products WHERE id=?',(eid,));R(x,404,'Товар не найден');return reply(x)
   return reply(rows(c,'SELECT * FROM products ORDER BY id DESC'))
  admin();R((method=='POST' and not eid) or (method=='PATCH' and eid),405,'Метод не поддерживается');d=h.body();c.execute('BEGIN IMMEDIATE');old=row(c,'SELECT * FROM products WHERE id=?',(eid,)) if eid else None;R(not eid or old,404,'Товар не найден');R(not eid or not row(c,"SELECT 1 FROM unf_links WHERE kind='product' AND local_id=? AND revision>0",(eid,)) or not any(k in d and d[k]!=old[k] for k in ('retail','dealer','stock')),409,'Цены и остатки управляются снимком 1С');x={**(old or {}),**d};sku=val(x,'sku',100).upper();name=val(x,'name');R(sku and name,400,'Укажите артикул и название');payload=dict(sku=sku,name=name,category=val(x,'category'),description=val(x,'description',5000),retail=num(x,'retail'),dealer=num(x,'dealer'),stock=num(x,'stock',0,10000000),active=num(x,'active',1,1));rid=save(c,'products',payload,eid);core.audit(c,u['id'],'update' if eid else 'create','products',rid,{});return reply(row(c,'SELECT * FROM products WHERE id=?',(rid,)),200 if eid else 201)
 m=re.fullmatch(r'/api/v1/orders(?:/(\d+))?',path)
 if m:
  eid=int(m[1]) if m[1] else None
  if method=='GET':
   if eid:return reply(get_order(eid))
   params=parse_qs(p.query);cid=params.get('client_id',[''])[0];R(not cid or cid.isdigit(),400,'Некорректный клиент');scope,args=core.owner_scope(u,'o.owner_id');return reply(rows(c,'SELECT o.*,cl.name AS client_name FROM orders o JOIN clients cl ON cl.id=o.client_id WHERE '+scope+(' AND o.client_id=?' if cid else '')+' ORDER BY o.id DESC', (*args,int(cid)) if cid else args))
  write();R((method=='POST' and not eid) or (method=='PATCH' and eid),405,'Метод не поддерживается');d=h.body();c.execute('BEGIN IMMEDIATE')
  if not eid:return reply(get_order(create(d)),201)
  old=get_order(eid);R(not row(c,"SELECT 1 FROM unf_links WHERE kind='order' AND local_id=? AND revision>0",(eid,)) or 'payment' not in d or d['payment']==old['payment'],409,'Оплата управляется снимком 1С');R(set(d)<= {'status','payment','shipping','address','delivery_method','notes'},400,'После создания состав и суммы фиксированы; создайте новый заказ при изменении');R(old['status']!='Отменён' or d.get('status','Отменён')=='Отменён',409,'Отменённый заказ нельзя возобновить');payload={k:core.enum(val(d,k,40),opts) for k,opts in [('status',ORDER_STATES),('payment',PAY),('shipping',SHIP)] if k in d};payload.update({k:val(d,k,n) for k,n in [('address',500),('delivery_method',100),('notes',5000)] if k in d});save(c,'orders',payload,eid);log(eid,'update',payload);return reply(get_order(eid))
 if path=='/api/v1/commerce/summary' and method=='GET':
  return reply(row(c,"SELECT count(*) AS orders,coalesce(sum(CASE WHEN status!='Отменён' THEN total ELSE 0 END),0) AS ordered_total,coalesce(sum(CASE WHEN status!='Отменён' AND payment='Оплачен' THEN total ELSE 0 END),0) AS fully_paid_order_total FROM orders"))
 if path=='/api/v1/exchange/events' and method=='GET':
  admin();return reply(rows(c,'SELECT id,event_key,status,error,order_id,attempts,created,updated FROM exchange_events ORDER BY id DESC LIMIT 200'))
 if path=='/api/v1/exchange/bitrix-demo' and method=='POST':
  admin();R(row(c,'SELECT value FROM meta WHERE key="mode"')['value']=='demo',403,'Тестовый адаптер только в демобазе');d=h.body();key=val(d,'event_key',120);ext=val(d,'external_id',120);R(key and ext,400,'Укажите идентификаторы события и заказа');body=json.dumps(d,sort_keys=True,ensure_ascii=False);digest=hashlib.sha256(body.encode()).hexdigest();c.execute('BEGIN IMMEDIATE');prev=row(c,'SELECT * FROM exchange_events WHERE event_key=?',(key,));R(not prev or prev['body_hash']==digest,409,'Идентификатор события уже использован для других данных');
  if prev and prev['status']=='processed':return reply({'status':'processed','order_id':prev['order_id'],'duplicate':True})
  if prev:eid=prev['id'];c.execute('UPDATE exchange_events SET attempts=attempts+1 WHERE id=?',(eid,))
  else:eid=c.execute('INSERT INTO exchange_events(event_key,body_hash,payload,status,attempts,created,updated) VALUES(?,?,?,?,?,?,?)',(key,digest,body,'pending',1,core.now(),core.now())).lastrowid
  c.execute('SAVEPOINT exchange_apply')
  try:
   existing=row(c,'SELECT * FROM orders WHERE source="bitrix-demo" AND external_id=?',(ext,));order=d.get('order');R(isinstance(order,dict),400,'Ожидается order');
   if existing:
    # New event for same order: never create duplicate or silently overwrite historical financial details.
    R(set(order)<= {'status','payment','shipping'},409,'Для существующего заказа допускается только обновление статусов');oid=existing['id'];R(not row(c,"SELECT 1 FROM unf_links WHERE kind='order' AND local_id=? AND revision>0",(oid,)) or 'payment' not in order or order['payment']==existing['payment'],409,'Оплата управляется снимком 1С');payload={k:core.enum(val(order,k,40),opts) for k,opts in [('status',ORDER_STATES),('payment',PAY),('shipping',SHIP)] if k in order};R(existing['status']!='Отменён' or payload.get('status','Отменён')=='Отменён',409,'Заказ отменён');save(c,'orders',payload,oid);log(oid,'bitrix-demo-update',payload)
   else:oid=create(order,'bitrix-demo',ext)
   c.execute('RELEASE exchange_apply');c.execute('UPDATE exchange_events SET status="processed",error="",order_id=?,updated=? WHERE id=?',(oid,core.now(),eid));return reply({'status':'processed','order_id':oid,'duplicate':False})
  except core.APIError as e:
   c.execute('ROLLBACK TO exchange_apply');c.execute('RELEASE exchange_apply');c.execute('UPDATE exchange_events SET status=?,error=?,updated=? WHERE id=?',('error',e.message,core.now(),eid));return reply({'status':'error','error':e.message,'event_id':eid},e.status)
 return False
