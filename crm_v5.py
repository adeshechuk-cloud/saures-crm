"""Sales workflow, immutable quotation snapshots and local communication drafts."""
import re, json
from local_documents import valid_snapshot
from local_pricing import quote_price
from datetime import date
from urllib.parse import parse_qs
PIPELINES=['Розница','B2B','Дилеры','ЖКХ','Проекты','Экспорт']
STAGES=['Выявление потребностей','Подбор оборудования','КП отправлено','Переговоры','Счёт выставлен','Успешна','Проиграна','Отложена']
TERMINAL=['Успешна','Проиграна']
DISCOUNT_LIMIT=1000 # demonstration policy, basis points

def migrate(c):
 c.executescript('''
 CREATE TABLE IF NOT EXISTS leads(id INTEGER PRIMARY KEY,client_id INTEGER NOT NULL REFERENCES clients(id),owner_id INTEGER NOT NULL REFERENCES users(id),title TEXT NOT NULL,pipeline TEXT NOT NULL,source TEXT NOT NULL,need TEXT NOT NULL,status TEXT NOT NULL,reason TEXT NOT NULL DEFAULT '',created TEXT NOT NULL,updated TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS deals(id INTEGER PRIMARY KEY,client_id INTEGER NOT NULL REFERENCES clients(id),owner_id INTEGER NOT NULL REFERENCES users(id),lead_id INTEGER UNIQUE REFERENCES leads(id),title TEXT NOT NULL,pipeline TEXT NOT NULL,stage TEXT NOT NULL,need TEXT NOT NULL,amount INTEGER NOT NULL DEFAULT 0,probability INTEGER NOT NULL DEFAULT 0,next_action TEXT NOT NULL,next_due TEXT NOT NULL,reason TEXT NOT NULL DEFAULT '',created TEXT NOT NULL,updated TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS deal_tasks(deal_id INTEGER NOT NULL REFERENCES deals(id),task_id INTEGER NOT NULL UNIQUE REFERENCES tasks(id),PRIMARY KEY(deal_id,task_id));
 CREATE TABLE IF NOT EXISTS quotes(id INTEGER PRIMARY KEY,deal_id INTEGER NOT NULL REFERENCES deals(id),version INTEGER NOT NULL,client_snapshot TEXT NOT NULL,title TEXT NOT NULL,tier TEXT NOT NULL,total INTEGER NOT NULL,valid_until TEXT NOT NULL,terms TEXT NOT NULL,status TEXT NOT NULL,order_id INTEGER UNIQUE REFERENCES orders(id),owner_id INTEGER NOT NULL REFERENCES users(id),created TEXT NOT NULL,updated TEXT NOT NULL,UNIQUE(deal_id,version));
 CREATE TABLE IF NOT EXISTS quote_items(id INTEGER PRIMARY KEY,quote_id INTEGER NOT NULL REFERENCES quotes(id),product_id INTEGER NOT NULL REFERENCES products(id),sku TEXT NOT NULL,name TEXT NOT NULL,quantity INTEGER NOT NULL,unit_price INTEGER NOT NULL,discount_bp INTEGER NOT NULL,line_total INTEGER NOT NULL);
 CREATE TABLE IF NOT EXISTS sales_drafts(id INTEGER PRIMARY KEY,deal_id INTEGER NOT NULL REFERENCES deals(id),channel TEXT NOT NULL,subject TEXT NOT NULL,body TEXT NOT NULL,owner_id INTEGER NOT NULL REFERENCES users(id),created TEXT NOT NULL,updated TEXT NOT NULL);
 CREATE INDEX IF NOT EXISTS deals_client ON deals(client_id);
 CREATE INDEX IF NOT EXISTS leads_client ON leads(client_id);
 ''')

def seed(c,core):
 if core.row(c,'SELECT value FROM meta WHERE key="sales_seed"'):return
 from datetime import timedelta
 clients=core.rows(c,'SELECT id FROM clients WHERE merged_into IS NULL ORDER BY id LIMIT 8')
 owner=core.row(c,'SELECT id FROM users WHERE login="manager" AND active=1')
 if not owner:owner=core.row(c,'SELECT id FROM users WHERE login="admin" AND active=1')
 if not owner:return
 for i,cl in enumerate(clients):
  cid=cl['id'];uid=owner['id'];pipe=PIPELINES[i%len(PIPELINES)];title='Демо: '+['Подбор контроллера','Монтаж учёта воды','Поставка дилеру','Диспетчеризация ЖКХ','Мониторинг температуры','Комплектация объекта','Подключение счётчиков','Поставка оборудования'][i]
  if i<4:
   core.save(c,'leads',dict(client_id=cid,owner_id=uid,title=title,pipeline=pipe,source='Демо',need='Синтетическая потребность',status='Новый' if i%2==0 else 'Квалифицирован'))
  else:
   due=(date.today()+timedelta(days=i)).isoformat();action='Уточнить комплектацию';did=core.save(c,'deals',dict(client_id=cid,owner_id=uid,title=title,pipeline=pipe,stage=STAGES[i-4],need='Синтетическая потребность',amount=1000000*i,probability=20+i*5,next_action=action,next_due=due));tid=core.save(c,'tasks',dict(title=action,client_id=cid,owner_id=uid,due=due,status='Открыта',notes='Демонстрационная сделка №'+str(did)));c.execute('INSERT INTO deal_tasks VALUES(?,?)',(did,tid))
 c.execute('INSERT INTO meta VALUES("sales_seed","1")')

def dispatch(h,c,u,path,method,p,core):
 if not path.startswith('/api/v1/sales/'):return False
 R=core.require; row=core.row; rows=core.rows; val=core.val; save=core.save; integer=core.integer
 route=path.removeprefix('/api/v1/sales/'); uid=u['id']
 def reply(x,status=200):c.commit();h.send(status,x);return True
 def get(table,id):
  x=row(c,f'SELECT * FROM {table} WHERE id=?',(id,));R(x,404,'Запись не найдена')
  if table in ('clients','leads','deals'):core.check_owner(u,x['owner_id'])
  if table=='quotes':get('deals',x['deal_id'])
  return x
 def client(id):
  x=get('clients',integer(id));R(not x['merged_into'],409,'Карточка объединена');return x
 def number(d,k,default=0,limit=10**12):
  v=d.get(k,default);R(type(v)==int and 0<=v<=limit,400,'Некорректное число: '+k);return v
 def day(d,k,required=False):
  v=val(d,k,10);R(v or not required,400,'Укажите дату: '+k)
  if v:
   try:R(date.fromisoformat(v).isoformat()==v,400,'Некорректная дата')
   except ValueError:raise core.APIError(400,'Некорректная дата')
  return v
 def log(action,entity,id,detail={}):core.audit(c,uid,action,entity,id,detail)
 def owner(d,default):
  v=integer(d.get('owner_id',default));core.check_assignment(u,v);R(row(c,'SELECT 1 FROM users WHERE id=? AND active=1 AND role IN ("admin","manager")',(v,)),400,'Исполнитель недоступен');return v
 def deal_payload(d):
  title=val(d,'title');R(title,400,'Укажите название');stage=core.enum(val(d,'stage',60,STAGES[0]),STAGES);reason=val(d,'reason',1000);action=val(d,'next_action',250);due=day(d,'next_due',stage not in TERMINAL);R(stage in TERMINAL or action,400,'Укажите следующее действие');R(stage!='Проиграна' or reason,400,'Укажите причину отказа');prob=number(d,'probability',20,100);prob=100 if stage=='Успешна' else 0 if stage=='Проиграна' else prob
  return dict(title=title,pipeline=core.enum(val(d,'pipeline',40,'B2B'),PIPELINES),need=val(d,'need',5000),stage=stage,reason=reason,next_action=action,next_due=due,amount=number(d,'amount'),probability=prob,owner_id=owner(d,uid))
 def next_task(deal):
  if deal['stage'] in TERMINAL:return
  # Reuse an existing open task with exactly the same next action, date and owner.
  old=row(c,'''SELECT t.id FROM tasks t JOIN deal_tasks l ON l.task_id=t.id WHERE l.deal_id=? AND t.title=? AND t.due=? AND t.owner_id=? AND t.status IN ('Открыта','В работе')''',(deal['id'],deal['next_action'],deal['next_due'],deal['owner_id']))
  if old:return
  tid=save(c,'tasks',dict(title=deal['next_action'],client_id=deal['client_id'],owner_id=deal['owner_id'],due=deal['next_due'],status='Открыта',notes='Следующее действие по сделке №'+str(deal['id'])));c.execute('INSERT INTO deal_tasks VALUES(?,?)',(deal['id'],tid));log('create','tasks',tid,{'deal_id':deal['id']})
 def quote(id):
  q=get('quotes',id);q['items']=rows(c,'SELECT * FROM quote_items WHERE quote_id=? ORDER BY id',(id,));return q
 if method=='GET':
  if route=='summary':
   scope,args=core.owner_scope(u,'owner_id');return reply(row(c,"SELECT count(*) AS deals,coalesce(sum(CASE WHEN stage NOT IN ('Успешна','Проиграна') THEN amount ELSE 0 END),0) AS pipeline_total,coalesce(sum(CASE WHEN stage NOT IN ('Успешна','Проиграна') THEN (amount*probability+50)/100 ELSE 0 END),0) AS weighted_total FROM deals WHERE "+scope,args))
  m=re.fullmatch(r'(leads|deals)(?:/(\d+))?',route)
  if m:
   t=m[1];id=int(m[2]) if m[2] else None;params=parse_qs(p.query);cid=params.get('client_id',[''])[0];R(not cid or cid.isdigit(),400,'Некорректный клиент');scope,args=core.owner_scope(u,'s.owner_id');data=rows(c,f'SELECT s.*,cl.name AS client_name,u.name AS owner_name FROM {t} s JOIN clients cl ON cl.id=s.client_id JOIN users u ON u.id=s.owner_id WHERE '+scope+(' AND s.id=?' if id else ' AND s.client_id=?' if cid else '')+' ORDER BY s.id DESC',(*args,id) if id else (*args,int(cid)) if cid else args)
   if not id:return reply(data)
   R(data,404,'Запись не найдена');x=data[0]
   if t=='deals':
    x['quotes']=rows(c,'SELECT * FROM quotes WHERE deal_id=? ORDER BY version DESC',(id,));task_scope,task_args=core.owner_scope(u,'t.owner_id');x['tasks']=rows(c,'SELECT t.* FROM tasks t JOIN deal_tasks l ON l.task_id=t.id WHERE l.deal_id=? AND '+task_scope+' ORDER BY t.id DESC',(id,*task_args));x['drafts']=rows(c,'SELECT * FROM sales_drafts WHERE deal_id=? ORDER BY id DESC',(id,))
   return reply(x)
  m=re.fullmatch(r'quotes/(\d+)',route)
  if m:return reply(quote(int(m[1])))
  raise core.APIError(404,'Маршрут не найден')
 R(u['role'] in ('admin','manager'),403,'Недостаточно прав');d=h.body();c.execute('BEGIN IMMEDIATE')
 if route=='leads' and method=='POST':
  cid=client(d.get('client_id'))['id'];title=val(d,'title');R(title,400,'Укажите название');id=save(c,'leads',dict(client_id=cid,owner_id=owner(d,uid),title=title,pipeline=core.enum(val(d,'pipeline',40,'B2B'),PIPELINES),source=val(d,'source',100,'Вручную'),need=val(d,'need',5000),status='Новый'));log('create','leads',id);return reply(get('leads',id),201)
 m=re.fullmatch(r'leads/(\d+)/(convert|reject|qualify)',route)
 if m and method=='POST':
  lead=get('leads',int(m[1]));action=m[2]
  if action=='convert':
   existing=row(c,'SELECT * FROM deals WHERE lead_id=?',(lead['id'],))
   if existing:core.check_owner(u,existing['owner_id']);return reply(existing)
   R(lead['status'] in ('Новый','Квалифицирован'),409,'Лид закрыт');payload=deal_payload({**lead,**d});id=save(c,'deals',dict(payload,client_id=lead['client_id'],lead_id=lead['id']));save(c,'leads',{'status':'Конвертирован'},lead['id']);x=get('deals',id);next_task(x);log('convert','leads',lead['id'],{'deal_id':id});return reply(x,201)
  R(lead['status'] in ('Новый','Квалифицирован'),409,'Лид закрыт');reason=val(d,'reason',1000);R(action!='reject' or reason,400,'Укажите причину');save(c,'leads',{'status':'Отклонён' if action=='reject' else 'Квалифицирован','reason':reason},lead['id']);log(action,'leads',lead['id']);return reply(get('leads',lead['id']))
 m=re.fullmatch(r'deals(?:/(\d+))?',route)
 if m and ((not m[1] and method=='POST') or (m[1] and method=='PATCH')):
  old=get('deals',int(m[1])) if m[1] else None;R(not old or old['stage'] not in TERMINAL,409,'Сделка закрыта');cid=old['client_id'] if old else client(d.get('client_id'))['id'];payload=deal_payload({**(old or {}),**d});id=save(c,'deals',dict(payload,client_id=cid),old['id'] if old else None);x=get('deals',id);next_task(x);log('update' if old else 'create','deals',id,payload);return reply(x,200 if old else 201)
 m=re.fullmatch(r'deals/(\d+)/(quotes|drafts|comment)',route)
 if m and method=='POST':
  deal=get('deals',int(m[1]));R(deal['stage'] not in TERMINAL,409,'Сделка закрыта');did=deal['id'];cl=client(deal['client_id']);kind=m[2]
  if kind=='comment':
   notes=val(d,'notes',5000);R(notes,400,'Укажите комментарий');id=save(c,'interactions',dict(client_id=cl['id'],kind='Комментарий',subject='Сделка №'+str(did),notes=notes,occurred=core.now(),author_id=uid));log('create','interactions',id,{'deal_id':did});return reply(get('interactions',id),201)
  if kind=='drafts':
   channel=core.enum(val(d,'channel',20,'email'),['email','messenger']);subject=val(d,'subject');body=val(d,'body',10000)
   if not body:body='Добрый день!\n\n'+('По итогам нашего общения: '+deal['need']+'\n\n' if deal['need'] else '')+('Следующее действие: '+deal['next_action']+'.\n\n' if deal['next_action'] else '')+'С уважением,\n'+u['name']+'\nSAURES\nwww.saures.ru'
   id=save(c,'sales_drafts',dict(deal_id=did,channel=channel,subject=subject or ('SAURES — '+deal['title'])[:250],body=body,owner_id=uid));log('create','sales_drafts',id,{'deal_id':did});return reply(get('sales_drafts',id),201)
  tier=core.enum(val(d,'tier',20,'retail'),['retail','dealer','contract']);items=d.get('items');R(isinstance(items,list) and 1<=len(items)<=100,400,'Укажите позиции');out=[]
  for item in items:
   R(isinstance(item,dict),400,'Некорректная позиция');pr=get('products',integer(item.get('product_id')));R(pr['active'],400,'Товар отключён');qty=number(item,'quantity',0,10000);R(qty>0,400,'Количество больше нуля');bp=number(item,'discount_bp',0,10000);price=quote_price(c,cl['id'],pr,item,core) if tier=='contract' else pr[tier];out.append((pr['id'],pr['sku'],pr['name'],qty,price,bp,(price*qty*(10000-bp)+5000)//10000))
  total=sum(x[-1] for x in out);R(total<=10**13,400,'Слишком большая сумма');ver=c.execute('SELECT coalesce(max(version),0)+1 FROM quotes WHERE deal_id=?',(did,)).fetchone()[0];valid=day(d,'valid_until',True);R(valid>=date.today().isoformat(),400,'Срок КП истёк');title=val(d,'title',250,'Коммерческое предложение');status='На согласовании' if any(x[-2]>DISCOUNT_LIMIT for x in out) else 'Готово';id=save(c,'quotes',dict(deal_id=did,version=ver,client_snapshot=cl['name'],title=title,tier=tier,total=total,valid_until=valid,terms=val(d,'terms',5000),status=status,owner_id=uid));c.executemany('INSERT INTO quote_items(quote_id,product_id,sku,name,quantity,unit_price,discount_bp,line_total) VALUES(?,?,?,?,?,?,?,?)',[(id,*x) for x in out]);log('create','quotes',id,{'version':ver});return reply(quote(id),201)
 m=re.fullmatch(r'quotes/(\d+)/(approve|reject|order)',route)
 if m and method=='POST':
  q=quote(int(m[1]));action=m[2];deal=get('deals',q['deal_id']);id=q['id']
  if action=='order' and q['order_id']:
   linked=get('orders',q['order_id']);core.check_owner(u,linked['owner_id']);return reply({'order_id':q['order_id'],'duplicate':True})
  R(valid_snapshot(q,q['items']),409,'Нарушена целостность спецификации');R(deal['stage'] not in TERMINAL,409,'Сделка закрыта');R(q['valid_until']>=date.today().isoformat(),409,'Срок КП истёк')
  if action!='order':
   R(u['role']=='admin',403,'Только администратор');R(q['status']=='На согласовании',409,'КП не ожидает согласования');save(c,'quotes',{'status':'Готово' if action=='approve' else 'Отклонено'},id);log(action,'quotes',id);return reply(quote(id))
  R(q['status']=='Готово',409,'КП не согласовано');R(all(get('products',i['product_id'])['active'] for i in q['items']),409,'Товар отключён');oid=save(c,'orders',dict(client_id=deal['client_id'],owner_id=deal['owner_id'],source='manual',external_id=None,status='Новый',payment='Не оплачен',shipping='Не отправлен',address='',delivery_method='',delivery_fee=0,total=q['total'],notes='КП №'+str(id)+' / сделка №'+str(deal['id'])));c.executemany('INSERT INTO order_items(order_id,product_id,sku,name,quantity,unit_price,discount_bp,line_total) VALUES(?,?,?,?,?,?,?,?)',[(oid,*[i[k] for k in ('product_id','sku','name','quantity','unit_price','discount_bp','line_total')]) for i in q['items']]);c.execute('INSERT INTO order_history(order_id,actor_id,action,detail,created) VALUES(?,?,?,?,?)',(oid,uid,'quote-create',json.dumps({'quote_id':id}),core.now()));save(c,'quotes',{'order_id':oid,'status':'Заказ создан'},id);log('create','orders',oid,{'quote_id':id});return reply({'order_id':oid,'duplicate':False},201)
 raise core.APIError(404,'Маршрут не найден')
