"""Local service desk. Internal access only; no live cloud or remote commands."""
import re, json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs

CATEGORIES=['Подключение','Связь','Показания','Прошивка','Датчики','Личный кабинет','API','Гарантия','Другое']
SLA={'P1':15,'P2':60,'P3':240,'P4':1440}
STEPS={'Новая':['В работе'],'В работе':['Ожидает клиента','Передана инженеру','Решена'],'Ожидает клиента':['В работе'],'Передана инженеру':['В работе','Решена'],'Решена':['Закрыта','В работе'],'Закрыта':['В работе']}
RMA_STEPS={'Новая':['Диагностика'],'Диагностика':['Ремонт','Замена','Отказ'],'Ремонт':['Готово'],'Замена':['Готово'],'Готово':['Закрыта'],'Отказ':['Закрыта']}

def migrate(c):
 c.executescript('''
 CREATE TABLE IF NOT EXISTS service_objects(id INTEGER PRIMARY KEY,client_id INTEGER NOT NULL REFERENCES clients(id),name TEXT NOT NULL,address TEXT NOT NULL,kind TEXT NOT NULL,notes TEXT NOT NULL,created TEXT NOT NULL,updated TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS service_devices(id INTEGER PRIMARY KEY,client_id INTEGER NOT NULL REFERENCES clients(id),object_id INTEGER REFERENCES service_objects(id),product_id INTEGER REFERENCES products(id),serial TEXT NOT NULL COLLATE NOCASE UNIQUE,model TEXT NOT NULL,revision TEXT NOT NULL,firmware TEXT NOT NULL,batch TEXT NOT NULL,installed TEXT NOT NULL,notes TEXT NOT NULL,created TEXT NOT NULL,updated TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS service_tickets(id INTEGER PRIMARY KEY,client_id INTEGER NOT NULL REFERENCES clients(id),object_id INTEGER REFERENCES service_objects(id),device_id INTEGER REFERENCES service_devices(id),owner_id INTEGER NOT NULL REFERENCES users(id),call_id INTEGER UNIQUE REFERENCES calls(id),title TEXT NOT NULL,description TEXT NOT NULL,category TEXT NOT NULL,priority TEXT NOT NULL,status TEXT NOT NULL,first_due TEXT NOT NULL,first_response TEXT NOT NULL DEFAULT '',resolution TEXT NOT NULL DEFAULT '',created TEXT NOT NULL,updated TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS service_history(id INTEGER PRIMARY KEY,ticket_id INTEGER NOT NULL REFERENCES service_tickets(id),actor_id INTEGER NOT NULL REFERENCES users(id),action TEXT NOT NULL,note TEXT NOT NULL,created TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS service_visits(ticket_id INTEGER PRIMARY KEY REFERENCES service_tickets(id),request_id INTEGER NOT NULL UNIQUE REFERENCES partner_requests(id));
 CREATE TABLE IF NOT EXISTS service_rma(id INTEGER PRIMARY KEY,ticket_id INTEGER NOT NULL REFERENCES service_tickets(id),device_id INTEGER NOT NULL REFERENCES service_devices(id),owner_id INTEGER NOT NULL REFERENCES users(id),status TEXT NOT NULL,warranty TEXT NOT NULL,diagnosis TEXT NOT NULL DEFAULT '',decision TEXT NOT NULL DEFAULT '',replacement_id INTEGER REFERENCES service_devices(id),created TEXT NOT NULL,updated TEXT NOT NULL);
 CREATE UNIQUE INDEX IF NOT EXISTS one_active_rma ON service_rma(device_id) WHERE status!='Закрыта';
 CREATE TABLE IF NOT EXISTS service_rma_history(id INTEGER PRIMARY KEY,rma_id INTEGER NOT NULL REFERENCES service_rma(id),actor_id INTEGER NOT NULL REFERENCES users(id),status TEXT NOT NULL,note TEXT NOT NULL,created TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS service_knowledge(id INTEGER PRIMARY KEY,title TEXT NOT NULL,category TEXT NOT NULL,body TEXT NOT NULL,author_id INTEGER NOT NULL REFERENCES users(id),published INTEGER NOT NULL DEFAULT 0,created TEXT NOT NULL,updated TEXT NOT NULL);
 CREATE INDEX IF NOT EXISTS service_ticket_client ON service_tickets(client_id);
 CREATE INDEX IF NOT EXISTS service_device_client ON service_devices(client_id);
 ''')

def make_ticket(c,core,uid,cid,title,description,category='Другое',priority='P3',object_id=None,device_id=None,call_id=None,owner=None):
 due=(datetime.now(timezone.utc)+timedelta(minutes=SLA[priority])).isoformat(timespec='seconds')
 tid=core.save(c,'service_tickets',dict(client_id=cid,object_id=object_id,device_id=device_id,owner_id=owner or uid,call_id=call_id,title=title,description=description,category=category,priority=priority,status='Новая',first_due=due))
 history(c,core,tid,uid,'create',description);return tid

def history(c,core,tid,uid,action,note=''):
 c.execute('INSERT INTO service_history(ticket_id,actor_id,action,note,created) VALUES(?,?,?,?,?)',(tid,uid,action,note,core.now()));core.audit(c,uid,action,'service_tickets',tid,{})

def seed(c,core):
 if core.row(c,'SELECT 1 FROM meta WHERE key="service_seed"'):return
 cl=core.row(c,'SELECT id FROM clients WHERE merged_into IS NULL ORDER BY id LIMIT 1');u=core.row(c,'SELECT id FROM users WHERE role="admin" AND active=1 LIMIT 1')
 if not cl or not u:return
 cid=cl['id'];uid=u['id'];oid=core.save(c,'service_objects',dict(client_id=cid,name='Демо объект',address='Условный адрес',kind='Офис',notes='Синтетические данные'))
 did=core.save(c,'service_devices',dict(client_id=cid,object_id=oid,product_id=None,serial='DEMO-SERVICE-001',model='SAURES R1',revision='',firmware='',batch='',installed='',notes='Демонстрационное устройство'))
 make_ticket(c,core,uid,cid,'Демо: нет показаний','Условное обращение','Показания','P3',oid,did)
 core.save(c,'service_knowledge',dict(title='Первичная диагностика связи',category='Связь',body='Уточнить модель, серийный номер, время последнего сеанса связи и характер проблемы. Перед изменением настроек проверить актуальную инструкцию.',author_id=uid,published=1))
 c.execute('INSERT INTO meta VALUES("service_seed","1")')

def dispatch(h,c,u,path,method,p,core):
 prefix='/api/v1/service/'
 if not path.startswith(prefix):return False
 R=core.require;row=core.row;rows=core.rows;val=core.val;save=core.save;uid=u['id'];route=path[len(prefix):];q=parse_qs(p.query)
 R(u['role'] in ('admin','manager'),403,'Сервис доступен сотрудникам')
 def reply(x,s=200):c.commit();h.send(s,x);return True
 def scope_for(table):
  if table in ('service_objects','service_devices') and u['role']=='manager':
   return ('client_id IN (SELECT id FROM clients WHERE owner_id=? AND merged_into IS NULL)',(uid,))
  if table in ('service_tickets','service_rma'):return core.owner_scope(u,'owner_id')
  return '1=1',()
 def get(table,i):
  scope,args=scope_for(table);x=row(c,'SELECT * FROM '+table+' WHERE id=? AND '+scope,(i,*args));R(x,404,'Запись не найдена');return x
 def ident(x):return core.integer(x) if x is not None else None
 def client(i):
  i=core.integer(i);core.accessible_client(c,u,i);return i
 def own(table,i,cid):
  i=ident(i)
  if i:R(row(c,'SELECT 1 FROM '+table+' WHERE id=? AND client_id=?',(i,cid)),400,'Запись принадлежит другому клиенту или отсутствует')
  return i
 def owner(i):
  i=core.integer(i);core.check_assignment(u,i);R(row(c,"SELECT 1 FROM users WHERE id=? AND active=1 AND role IN ('admin','manager')",(i,)),400,'Исполнитель недоступен');return i
 def required(d,k,n=250):
  x=val(d,k,n);R(x,400,'Заполните '+k);return x
 def detail(t,i):
  x=get(t,i)
  if t=='service_tickets':
   x['history']=rows(c,'SELECT * FROM service_history WHERE ticket_id=? ORDER BY id',(i,));visit_scope,visit_args=core.owner_scope(u,'r.owner_id');x['visit']=row(c,'SELECT v.request_id,r.status FROM service_visits v JOIN partner_requests r ON r.id=v.request_id WHERE v.ticket_id=? AND '+visit_scope,(i,*visit_args));scope,args=scope_for('service_rma');x['rma']=rows(c,'SELECT * FROM service_rma WHERE ticket_id=? AND '+scope,(i,*args))
  if t=='service_rma':x['history']=rows(c,'SELECT * FROM service_rma_history WHERE rma_id=? ORDER BY id',(i,))
  if t=='service_devices':
   scope,args=scope_for('service_tickets');x['tickets']=rows(c,'SELECT id,title,status FROM service_tickets WHERE device_id=? AND '+scope+' ORDER BY id DESC',(i,*args));scope,args=scope_for('service_rma');x['rma']=rows(c,'SELECT id,status,warranty,replacement_id FROM service_rma WHERE device_id=? AND '+scope+' ORDER BY id DESC',(i,*args))
  return x
 if route=='summary' and method=='GET':
  scope,args=scope_for('service_tickets');ts,ta=core.owner_scope(u,'t.owner_id');ds,da=scope_for('service_devices')
  return reply(dict(tickets=row(c,"SELECT count(*) total, sum(CASE WHEN status NOT IN ('Решена','Закрыта') THEN 1 ELSE 0 END) active, sum(CASE WHEN first_response='' AND first_due<? AND status!='Закрыта' THEN 1 ELSE 0 END) overdue FROM service_tickets WHERE "+scope,(core.now(),*args)),models=rows(c,'SELECT d.model,count(t.id) AS tickets,count(DISTINCT d.id) AS devices FROM (SELECT * FROM service_devices WHERE '+ds+') d LEFT JOIN service_tickets t ON t.device_id=d.id AND '+ts+' GROUP BY d.model ORDER BY tickets DESC',(*da,*ta)),categories=rows(c,'SELECT category,count(*) total FROM service_tickets WHERE '+scope+' GROUP BY category',args),cloud='disabled'))
 m=re.fullmatch(r'(objects|devices|tickets|rma|knowledge)(?:/(\d+))?(?:/(transition|note|visit))?',route);R(m,404,'Маршрут не найден');kind=m[1];i=int(m[2]) if m[2] else None;op=m[3];t='service_'+kind
 if method=='GET':
  R(not op,405,'Метод не поддерживается')
  if i:
   x=detail(t,i);R(kind!='knowledge' or u['role']=='admin' or x['published'],404,'Запись не найдена');return reply(x)
  scope,params=scope_for(t);where=[scope];args=list(params)
  if 'client_id' in q:
   R(kind in ('objects','devices','tickets'),400,'Фильтр не поддерживается');raw=q['client_id'][0];R(raw.isdigit() and int(raw)>0,400,'Некорректный ID');where.append('client_id=?');args.append(int(raw))
  if kind=='knowledge' and u['role']!='admin':where.append('published=1')
  search=q.get('q',[''])[0].casefold()[:250];data=rows(c,'SELECT * FROM '+t+(' WHERE '+' AND '.join(where) if where else '')+' ORDER BY id DESC',args);return reply([x for x in data if not search or search in ' '.join(map(str,x.values())).casefold()][:1000])
 R(method=='POST' or (method=='PATCH' and i and not op),405,'Метод не поддерживается');d=h.body();c.execute('BEGIN IMMEDIATE');old=get(t,i) if i else None
 if i and op:
  R(method=='POST',405,'Метод не поддерживается')
  if kind=='tickets':
   note=val(d,'note',5000)
   if op=='note':R(note,400,'Введите комментарий');history(c,core,i,uid,'note',note)
   elif op=='transition':
    status=val(d,'status');R(status in STEPS.get(old['status'],[]),409,'Недопустимый переход');R(note,400,'Укажите результат или причину');patch={'status':status}
    if status=='В работе' and not old['first_response']:patch['first_response']=core.now()
    if status=='Решена':patch['resolution']=note
    if status=='В работе' and old['status'] in ('Решена','Закрыта'):patch['resolution']=''
    save(c,t,patch,i);history(c,core,i,uid,status,note)
   elif op=='visit':
    existing=row(c,'SELECT request_id FROM service_visits WHERE ticket_id=?',(i,))
    if existing:return reply(detail(t,i))
    R(old['status'] not in ('Решена','Закрыта'),409,'Обращение завершено');address=required(d,'address',500);rid=save(c,'partner_requests',dict(client_id=old['client_id'],owner_id=old['owner_id'],title=old['title'],kind='Диагностика',address=address,need=old['description'],status='Новая'));c.execute('INSERT INTO service_visits VALUES(?,?)',(i,rid));history(c,core,i,uid,'visit',str(rid))
   return reply(detail(t,i))
  if kind=='rma' and op=='transition':
   status=val(d,'status');R(status in RMA_STEPS.get(old['status'],[]),409,'Недопустимый переход');note=required(d,'note',5000);patch={'status':status}
   if status in ('Ремонт','Замена','Отказ'):patch['decision']=note
   if status=='Диагностика':patch['diagnosis']=note
   if old['status']=='Замена' and status=='Готово':
    replacement=core.integer(d.get('replacement_id'));dev=get('service_devices',old['device_id']);R(replacement!=dev['id'] and own('service_devices',replacement,dev['client_id']),400,'Укажите другое устройство того же клиента');patch['replacement_id']=replacement
   save(c,t,patch,i);c.execute('INSERT INTO service_rma_history(rma_id,actor_id,status,note,created) VALUES(?,?,?,?,?)',(i,uid,status,note,core.now()));core.audit(c,uid,'transition',t,i,{'status':status});return reply(detail(t,i))
  raise core.APIError(404,'Операция не найдена')
 R(not op and (not i or method=='PATCH'),405,'Используйте PATCH');x={**(old or {}),**d}
 if kind=='objects':
  cid=client(x.get('client_id'));R(not old or cid==old['client_id'],400,'Смена клиента запрещена');payload=dict(client_id=cid,name=required(x,'name'),address=required(x,'address',500),kind=val(x,'kind'),notes=val(x,'notes',5000))
 elif kind=='devices':
  cid=client(x.get('client_id'));R(not old or cid==old['client_id'],400,'Смена клиента запрещена');oid=own('service_objects',x.get('object_id'),cid);pid=ident(x.get('product_id'));R(not pid or row(c,'SELECT 1 FROM products WHERE id=?',(pid,)),400,'Товар не найден');serial=required(x,'serial',100).upper();R(not old or serial==old['serial'],400,'Серийный номер неизменяем');installed=val(x,'installed',10)
  if installed:
   try:R(datetime.strptime(installed,'%Y-%m-%d').date().isoformat()==installed,400,'Некорректная дата')
   except ValueError:raise core.APIError(400,'Некорректная дата')
  payload=dict(client_id=cid,object_id=oid,product_id=pid,serial=serial,model=required(x,'model'),revision=val(x,'revision'),firmware=val(x,'firmware'),batch=val(x,'batch'),installed=installed,notes=val(x,'notes',5000))
 elif kind=='tickets':
  R(not old,405,'Изменения через историю и переходы');cid=client(x.get('client_id'));oid=own('service_objects',x.get('object_id'),cid);did=own('service_devices',x.get('device_id'),cid)
  if did:
   dev=get('service_devices',did);R(not oid or dev['object_id']==oid,400,'Устройство находится на другом объекте');oid=dev['object_id']
  tid=make_ticket(c,core,uid,cid,required(x,'title'),required(x,'description',5000),core.enum(val(x,'category',40,'Другое'),CATEGORIES),core.enum(val(x,'priority',2,'P3'),list(SLA)),oid,did,owner=owner(x.get('owner_id',uid)));return reply(detail(t,tid),201)
 elif kind=='rma':
  R(not old,405,'Изменения через переходы');ticket=get('service_tickets',core.integer(x.get('ticket_id')));did=core.integer(x.get('device_id'));R(ticket['device_id']==did,400,'Устройство должно быть привязано к обращению');payload=dict(ticket_id=ticket['id'],device_id=did,owner_id=owner(x.get('owner_id',uid)),status='Новая',warranty=core.enum(val(x,'warranty',40,'Не проверена'),['Не проверена','Подтверждена','Не подтверждена']))
 elif kind=='knowledge':
  R(u['role']=='admin',403,'Только администратор');pub=x.get('published',0);R(type(pub)==int and pub in (0,1),400,'Некорректный статус');payload=dict(title=required(x,'title'),category=val(x,'category'),body=required(x,'body',20000),published=pub,author_id=old['author_id'] if old else uid)
 rid=save(c,t,payload,i);core.audit(c,uid,'update' if i else 'create',t,rid,{})
 if kind=='rma':c.execute('INSERT INTO service_rma_history(rma_id,actor_id,status,note,created) VALUES(?,?,?,?,?)',(rid,uid,'Новая','',core.now()))
 return reply(detail(t,rid),200 if i else 201)
