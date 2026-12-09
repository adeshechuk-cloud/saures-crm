"""Local partner portal. Separate authentication and assignment-scoped access."""
import base64, binascii, hashlib, hmac, re, secrets, json
from datetime import datetime, timezone, timedelta
from http.cookies import SimpleCookie
from urllib.parse import parse_qs

STEPS={'Передана': ['Принята','Отклонена'], 'Принята':['Связь с клиентом','Отказ клиента'], 'Связь с клиентом':['Монтаж запланирован','Отказ клиента'], 'Монтаж запланирован':['В работе','Отказ клиента'], 'В работе':['Отчёт предоставлен','Отказ клиента'], 'Требуется доработка':['Отчёт предоставлен']}
TERMINAL=('Закрыта','Отменена')
REASSIGN=('Передана','Отклонена','Отказ клиента')

def migrate(c):
 c.executescript('''
 CREATE TABLE IF NOT EXISTS partner_users(id INTEGER PRIMARY KEY,dealer_id INTEGER NOT NULL REFERENCES dealers(id),login TEXT NOT NULL UNIQUE,password TEXT NOT NULL,name TEXT NOT NULL,role TEXT NOT NULL CHECK(role IN ('owner','installer')),active INTEGER NOT NULL DEFAULT 1);
 CREATE TABLE IF NOT EXISTS partner_sessions(token TEXT PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES partner_users(id),csrf TEXT NOT NULL,expires TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS partner_requests(id INTEGER PRIMARY KEY,client_id INTEGER NOT NULL REFERENCES clients(id),owner_id INTEGER NOT NULL REFERENCES users(id),title TEXT NOT NULL,kind TEXT NOT NULL,address TEXT NOT NULL,need TEXT NOT NULL,status TEXT NOT NULL,created TEXT NOT NULL,updated TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS partner_assignments(id INTEGER PRIMARY KEY,request_id INTEGER NOT NULL REFERENCES partner_requests(id),dealer_id INTEGER NOT NULL REFERENCES dealers(id),installer_id INTEGER REFERENCES partner_users(id),status TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1,assigned TEXT NOT NULL,accept_due TEXT NOT NULL,contact_due TEXT NOT NULL DEFAULT '',accepted TEXT NOT NULL DEFAULT '',contacted TEXT NOT NULL DEFAULT '',visit TEXT NOT NULL DEFAULT '',reason TEXT NOT NULL DEFAULT '',updated TEXT NOT NULL);
 CREATE UNIQUE INDEX IF NOT EXISTS partner_one_assignment ON partner_assignments(request_id) WHERE active=1;
 CREATE TABLE IF NOT EXISTS partner_history(id INTEGER PRIMARY KEY,request_id INTEGER NOT NULL REFERENCES partner_requests(id),assignment_id INTEGER REFERENCES partner_assignments(id),actor TEXT NOT NULL,status TEXT NOT NULL,note TEXT NOT NULL,created TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS partner_reports(id INTEGER PRIMARY KEY,assignment_id INTEGER NOT NULL REFERENCES partner_assignments(id),version INTEGER NOT NULL,author_id INTEGER NOT NULL REFERENCES partner_users(id),work TEXT NOT NULL,serials TEXT NOT NULL,equipment_cost INTEGER NOT NULL,labor_cost INTEGER NOT NULL,result TEXT NOT NULL,created TEXT NOT NULL,UNIQUE(assignment_id,version));
 CREATE TABLE IF NOT EXISTS partner_photos(id INTEGER PRIMARY KEY,report_id INTEGER NOT NULL REFERENCES partner_reports(id),mime TEXT NOT NULL,content BLOB NOT NULL);
 ''')

def seed(c,core):
 if core.row(c,'SELECT 1 FROM meta WHERE key="partner_seed"'):return
 dealers=core.rows(c,'SELECT id FROM dealers ORDER BY id LIMIT 2'); clients=core.rows(c,'SELECT id FROM clients WHERE merged_into IS NULL ORDER BY id DESC LIMIT 3'); owner=core.row(c,'SELECT id FROM users WHERE login="manager"')
 if len(dealers)<2 or not clients or not owner:return
 for i,d in enumerate(dealers):
  c.execute('INSERT INTO partner_users(dealer_id,login,password,name,role) VALUES(?,?,?,?,?)',(d['id'],'partner'+str(i+1),core.password_hash('DemoPartner!2026'),'Демо-партнёр '+str(i+1),'owner'))
 for i,cl in enumerate(clients):
  rid=core.save(c,'partner_requests',dict(client_id=cl['id'],owner_id=owner['id'],title='Демо: монтаж '+str(i+1),kind='Монтаж',address='Демонстрационный объект',need='Синтетическая заявка: подключить контроллер',status='Новая'))
  if i<2: assign(c,core,rid,dealers[i]['id'])
 c.execute('INSERT INTO meta VALUES("partner_seed","1")')

def stamp(hours=0):return (datetime.now(timezone.utc)+timedelta(hours=hours)).isoformat(timespec='seconds')
def history(c,core,rid,aid,actor,status,note=''):
 c.execute('INSERT INTO partner_history(request_id,assignment_id,actor,status,note,created) VALUES(?,?,?,?,?,?)',(rid,aid,actor,status,note,core.now()))
def assign(c,core,rid,did):
 n=core.now(); aid=c.execute('INSERT INTO partner_assignments(request_id,dealer_id,status,assigned,accept_due,updated) VALUES(?,?,?,?,?,?)',(rid,did,'Передана',n,stamp(2),n)).lastrowid
 core.save(c,'partner_requests',{'status':'Передана'},rid);history(c,core,rid,aid,'SAURES','Передана');return aid

def photo_body(h,core):
 try:
  n=int(h.headers.get('Content-Length','0'));core.require(0<n<=2900000,400,'Запрос слишком большой');d=json.loads(h.rfile.read(n));core.require(isinstance(d,dict),400,'Ожидается объект JSON');return d
 except (ValueError,UnicodeError):raise core.APIError(400,'Некорректный JSON')

def metrics(data):
 n=len(data); done=sum(x['status']=='Закрыта' for x in data); failed=sum(x['status'] in ('Отклонена','Отказ клиента','Отменена','Передана другому') for x in data)
 return dict(total=n,closed=done,failed=failed,open=n-done-failed,conversion=round(100*done/n,1) if n else 0,overdue=sum((x['status']=='Передана' and x['accept_due']<stamp()) or (x['status']=='Принята' and x['contact_due'] and x['contact_due']<stamp()) for x in data))

def dispatch(h,c,u,path,method,p,core):
 if not path.startswith('/api/v1/dispatch/'):return False
 R=core.require; row=core.row; rows=core.rows; val=core.val; route=path.removeprefix('/api/v1/dispatch/')
 def reply(x,s=200):c.commit();h.send(s,x);return True
 def get(rid):
  r=row(c,'SELECT * FROM partner_requests WHERE id=?',(rid,));R(r,404,'Заявка не найдена');core.check_owner(u,r['owner_id']);return r
 def active(rid):return row(c,'SELECT * FROM partner_assignments WHERE request_id=? AND active=1',(rid,))
 if method=='GET':
  if route=='accounts':
   R(u['role']=='admin',403,'Только администратор');return reply(rows(c,'SELECT id,dealer_id,login,name,role,active FROM partner_users ORDER BY id'))
  if route=='requests':
   scope,args=core.owner_scope(u,'r.owner_id');return reply(rows(c,'SELECT r.*,cl.name AS client_name,a.dealer_id,dc.name AS dealer_name,a.accept_due,a.contact_due FROM partner_requests r JOIN clients cl ON cl.id=r.client_id LEFT JOIN partner_assignments a ON a.request_id=r.id AND a.active=1 LEFT JOIN dealers d ON d.id=a.dealer_id LEFT JOIN clients dc ON dc.id=d.client_id WHERE '+scope+' ORDER BY r.id DESC',args))
  if route=='summary':
   scope,args=core.owner_scope(u,'r.owner_id');data=rows(c,'SELECT a.*,cl.name AS dealer_name FROM partner_assignments a JOIN dealers d ON d.id=a.dealer_id JOIN clients cl ON cl.id=d.client_id JOIN partner_requests r ON r.id=a.request_id WHERE '+scope,args);return reply([dict(dealer_id=i,dealer_name=next(x['dealer_name'] for x in data if x['dealer_id']==i),**metrics([x for x in data if x['dealer_id']==i])) for i in sorted({x['dealer_id'] for x in data})])
  m=re.fullmatch(r'requests/(\d+)',route)
  if m:
   rid=int(m[1]);r=get(rid);r['assignments']=rows(c,'SELECT a.*,cl.name AS dealer_name FROM partner_assignments a JOIN dealers d ON d.id=a.dealer_id JOIN clients cl ON cl.id=d.client_id WHERE a.request_id=? ORDER BY a.id DESC',(rid,));r['history']=rows(c,'SELECT * FROM partner_history WHERE request_id=? ORDER BY id DESC',(rid,));r['reports']=reports(c,core,'a.request_id=?',(rid,));return reply(r)
  m=re.fullmatch(r'photos/(\d+)',route)
  if m:
   pid=int(m[1]);scope,args=core.owner_scope(u,'q.owner_id');R(row(c,'SELECT 1 FROM partner_photos p JOIN partner_reports r ON r.id=p.report_id JOIN partner_assignments a ON a.id=r.assignment_id JOIN partner_requests q ON q.id=a.request_id WHERE p.id=? AND '+scope,(pid,*args)),404,'Фото не найдено');return send_photo(h,c,core,pid)
  return False
 R(u['role'] in ('admin','manager'),403,'Недостаточно прав');R(method=='POST',405,'Метод не поддерживается');d=h.body();c.execute('BEGIN IMMEDIATE')
 if route=='accounts':
  R(u['role']=='admin',403,'Только администратор');account=create_account(c,core,d);core.audit(c,u['id'],'create','partner_users',account['id'],{'dealer_id':account['dealer_id']});return reply(account,201)
 m=re.fullmatch(r'accounts/(\d+)/disable',route)
 if m:
  R(u['role']=='admin',403,'Только администратор');pid=int(m[1]);R(row(c,'SELECT 1 FROM partner_users WHERE id=?',(pid,)),404,'Учётная запись не найдена');c.execute('UPDATE partner_users SET active=0 WHERE id=?',(pid,));c.execute('DELETE FROM partner_sessions WHERE user_id=?',(pid,));core.audit(c,u['id'],'disable','partner_users',pid,{});return reply({'ok':True})
 if route=='requests':
  cid=core.integer(d.get('client_id'));core.accessible_client(c,u,cid);title=val(d,'title');need=val(d,'need',5000);R(title and need,400,'Укажите название и задачу');rid=core.save(c,'partner_requests',dict(client_id=cid,owner_id=u['id'],title=title,kind=core.enum(val(d,'kind',50,'Монтаж'),['Монтаж','Диагностика','Консультация','Гарантия','Настройка']),address=val(d,'address',500),need=need,status='Новая'));history(c,core,rid,None,'SAURES','Новая');core.audit(c,u['id'],'create','partner_requests',rid,{});return reply(get(rid),201)
 m=re.fullmatch(r'requests/(\d+)/(assign|review|cancel)',route);R(m,404,'Маршрут не найден');rid=int(m[1]);r=get(rid);a=active(rid);action=m[2];R(r['status'] not in TERMINAL,409,'Заявка закрыта')
 if action=='assign':
  did=core.integer(d.get('dealer_id'));R(row(c,'SELECT 1 FROM dealers WHERE id=?',(did,)),400,'Дилер не найден');R(not a or a['status'] in REASSIGN,409,'Нельзя переназначить выполняемую заявку');R(not a or a['dealer_id']!=did,409,'Дилер уже назначен');
  if a:
   c.execute('UPDATE partner_assignments SET active=0,status="Передана другому",updated=? WHERE id=?',(core.now(),a['id']));history(c,core,rid,a['id'],'SAURES','Передана другому')
  assign(c,core,rid,did)
 elif action=='review':
  R(a and a['status']=='Отчёт предоставлен',409,'Нет отчёта для проверки');decision=core.enum(d.get('decision'),['approve','revise']);note=val(d,'note',2000);R(decision=='approve' or note,400,'Укажите замечания');status='Закрыта' if decision=='approve' else 'Требуется доработка';change(c,core,a,status,'SAURES',note)
 else:
  note=val(d,'note',2000);R(note,400,'Укажите причину');
  if a:change(c,core,a,'Отменена','SAURES',note)
  else:core.save(c,'partner_requests',{'status':'Отменена'},rid);history(c,core,rid,None,'SAURES','Отменена',note)
 core.audit(c,u['id'],action,'partner_requests',rid,{});return reply(get(rid))

def create_account(c,core,d,dealer_id=None):
 R=core.require;val=core.val;did=dealer_id or core.integer(d.get('dealer_id'));R(core.row(c,'SELECT 1 FROM dealers WHERE id=?',(did,)),400,'Дилер не найден');login=val(d,'login',100);name=val(d,'name');password=val(d,'password',250);R(re.fullmatch(r'[A-Za-z0-9_.-]{3,100}',login) and name and len(password)>=12,400,'Укажите логин латиницей, имя и пароль от 12 символов');role='installer' if dealer_id else core.enum(d.get('role','owner'),['owner','installer']);pid=c.execute('INSERT INTO partner_users(dealer_id,login,password,name,role) VALUES(?,?,?,?,?)',(did,login,core.password_hash(password),name,role)).lastrowid;return dict(id=pid,dealer_id=did,login=login,name=name,role=role,active=1)

def change(c,core,a,status,actor,note='',extra=None):
 x={'status':status,'updated':core.now(),**(extra or {})};c.execute('UPDATE partner_assignments SET '+','.join(k+'=?' for k in x)+' WHERE id=?',(*x.values(),a['id']));core.save(c,'partner_requests',{'status':status},a['request_id']);history(c,core,a['request_id'],a['id'],actor,status,note)

def reports(c,core,where,args):
 out=core.rows(c,'SELECT r.* FROM partner_reports r JOIN partner_assignments a ON a.id=r.assignment_id WHERE '+where+' ORDER BY r.id DESC',args)
 for r in out:r['photos']=core.rows(c,'SELECT id,mime FROM partner_photos WHERE report_id=?',(r['id'],))
 return out

def send_photo(h,c,core,pid,u=None):
 sql='SELECT p.mime,p.content FROM partner_photos p JOIN partner_reports r ON r.id=p.report_id JOIN partner_assignments a ON a.id=r.assignment_id WHERE p.id=?';args=[pid]
 if u:
  sql+=' AND a.active=1 AND a.dealer_id=?';args.append(u['dealer_id'])
  if u['role']=='installer':sql+=' AND a.installer_id=?';args.append(u['id'])
 r=core.row(c,sql,args);core.require(r,404,'Фото не найдено');h.send(200,r['content'],r['mime']);return True

def portal(h,c,path,method,p,core):
 R=core.require;row=core.row;rows=core.rows;val=core.val;route=path.removeprefix('/api/v1/partner/')
 def reply(x,s=200,cookie=None):c.commit();h.send(s,x,cookie=cookie);return True
 if route=='login' and method=='POST':
  d=h.body();u=row(c,'SELECT * FROM partner_users WHERE login=? AND active=1',(val(d,'login',100),));pw=val(d,'password',250);R(u and core.check_password(pw,u['password']),401,'Неверный логин или пароль');token=secrets.token_urlsafe(32);csrf=secrets.token_urlsafe(32);c.execute('DELETE FROM partner_sessions WHERE expires<?',(stamp(),));c.execute('INSERT INTO partner_sessions VALUES(?,?,?,?)',(hashlib.sha256(token.encode()).hexdigest(),u['id'],csrf,stamp(8)));return reply({'ok':True},cookie=f'saures_partner={token}; HttpOnly; SameSite=Strict; Path=/api/v1/partner/; Max-Age=28800')
 try:token=SimpleCookie(h.headers.get('Cookie',''))['saures_partner'].value
 except (KeyError,ValueError):token=''
 tok=hashlib.sha256(token.encode()).hexdigest();u=row(c,'SELECT u.id,u.dealer_id,u.name,u.role,s.csrf FROM partner_sessions s JOIN partner_users u ON u.id=s.user_id WHERE s.token=? AND s.expires>? AND u.active=1',(tok,stamp()));R(u,401,'Войдите в кабинет дилера')
 if method!='GET':R(hmac.compare_digest(h.headers.get('X-CSRF-Token',''),u['csrf']),403,'Недействительный защитный токен')
 if route=='me' and method=='GET':return reply(u)
 if route=='logout' and method=='POST':c.execute('DELETE FROM partner_sessions WHERE token=?',(tok,));return reply({'ok':True},cookie='saures_partner=; HttpOnly; SameSite=Strict; Path=/api/v1/partner/; Max-Age=0')
 import local_partner_workspace
 if local_partner_workspace.dispatch(h,c,u,route,method,p,core):return True
 scope='a.active=1 AND a.dealer_id=?'+(' AND a.installer_id=?' if u['role']=='installer' else '');args=(u['dealer_id'],)+( (u['id'],) if u['role']=='installer' else ())
 if method=='GET':
  if route in ('requests','summary'):
   data=rows(c,'SELECT a.id AS assignment_id,a.status,a.accept_due,a.contact_due,a.visit,a.installer_id,r.id,r.title,r.kind FROM partner_assignments a JOIN partner_requests r ON r.id=a.request_id WHERE '+scope+' ORDER BY a.id DESC',args);return reply(metrics(data) if route=='summary' else data)
  if route=='employees':R(u['role']=='owner',403,'Только руководитель');return reply(rows(c,'SELECT id,name,login,role,active FROM partner_users WHERE dealer_id=?',(u['dealer_id'],)))
  m=re.fullmatch(r'photos/(\d+)',route)
  if m:return send_photo(h,c,core,int(m[1]),u)
 m=re.fullmatch(r'requests/(\d+)(?:/(status|report|installer))?',route)
 if route=='employees' and method=='POST':R(u['role']=='owner',403,'Только руководитель');d=h.body();c.execute('BEGIN IMMEDIATE');return reply(create_account(c,core,d,u['dealer_id']),201)
 R(m,404,'Маршрут не найден');rid=int(m[1]);action=m[2];
 if method!='GET':
  R(method=='POST',405,'Метод не поддерживается');d=photo_body(h,core) if action=='report' else h.body();c.execute('BEGIN IMMEDIATE')
 a=row(c,'SELECT a.* FROM partner_assignments a WHERE a.request_id=? AND '+scope,(rid,*args));R(a,404,'Заявка не найдена');r=row(c,'SELECT r.id,r.title,r.kind,r.need,r.address,cl.name AS client_name,cl.phone,cl.email FROM partner_requests r JOIN clients cl ON cl.id=r.client_id WHERE r.id=?',(rid,))
 if method=='GET':
  R(not action,404,'Маршрут не найден');
  if a['status'] in ('Передана','Отклонена','Отменена','Отказ клиента'):r.pop('phone');r.pop('email');r.pop('client_name');r.pop('address')
  return reply(dict(**r,assignment=a,history=rows(c,'SELECT actor,status,note,created FROM partner_history WHERE assignment_id=? ORDER BY id DESC',(a['id'],)),reports=reports(c,core,'a.id=?',(a['id'],))))
 actor='Дилер: '+u['name'];R(a['status'] not in TERMINAL,409,'Заявка закрыта')
 if action=='installer':
  R(u['role']=='owner' and a['status'] not in ('Отклонена','Отказ клиента'),403,'Недоступно');iid=core.integer(d.get('installer_id'));R(row(c,'SELECT 1 FROM partner_users WHERE id=? AND dealer_id=? AND active=1 AND role="installer"',(iid,u['dealer_id'])),400,'Монтажник не найден');c.execute('UPDATE partner_assignments SET installer_id=?,updated=? WHERE id=?',(iid,stamp(),a['id']));history(c,core,rid,a['id'],actor,a['status'],'Назначен монтажник')
 elif action=='status':
  status=val(d,'status',60);R(status in STEPS.get(a['status'],[]) and status!='Отчёт предоставлен',409,'Недопустимый переход');note=val(d,'note',2000);extra={};R(status not in ('Отклонена','Отказ клиента') or note,400,'Укажите причину');
  if status=='Принята':extra={'accepted':stamp(),'contact_due':stamp(4)}
  if status=='Связь с клиентом':extra={'contacted':stamp()}
  if status=='Монтаж запланирован':
   visit=val(d,'visit',40)
   try:dt=datetime.fromisoformat(visit);R(dt.tzinfo is not None,400,'Укажите часовой пояс')
   except ValueError:raise core.APIError(400,'Некорректная дата выезда')
   extra={'visit':dt.isoformat()}
  if status in ('Отклонена','Отказ клиента'):extra={'reason':note}
  change(c,core,a,status,actor,note,extra)
 elif action=='report':
  R(a['status'] in ('В работе','Требуется доработка'),409,'Отчёт пока недоступен');work=val(d,'work',5000);serials=val(d,'serials',2000);result=core.enum(d.get('result'),['Полностью','Частично']);R(work,400,'Опишите работы');costs=[d.get(k,0) for k in ('equipment_cost','labor_cost')];R(all(type(x)==int and 0<=x<=10**12 for x in costs),400,'Некорректная стоимость');photos=d.get('photos',[]);R(isinstance(photos,list) and len(photos)<=2,400,'До двух фотографий');R(r['kind']!='Монтаж' or photos,400,'Добавьте фото монтажа');verified=[]
  for x in photos:
   R(isinstance(x,dict),400,'Некорректное фото');mime=x.get('mime');R(mime in ('image/jpeg','image/png'),400,'Только JPEG или PNG')
   try:b=base64.b64decode(x.get('data',''),validate=True)
   except (ValueError,TypeError,binascii.Error):raise core.APIError(400,'Некорректный файл')
   R(0<len(b)<=1000000 and (b.startswith(b'\xff\xd8\xff') if mime=='image/jpeg' else b.startswith(b'\x89PNG\r\n\x1a\n')),400,'Формат или размер фотографии неверен');verified.append((mime,b))
  v=row(c,'SELECT coalesce(max(version),0)+1 AS v FROM partner_reports WHERE assignment_id=?',(a['id'],))['v'];rep=c.execute('INSERT INTO partner_reports(assignment_id,version,author_id,work,serials,equipment_cost,labor_cost,result,created) VALUES(?,?,?,?,?,?,?,?,?)',(a['id'],v,u['id'],work,serials,*costs,result,stamp())).lastrowid
  c.executemany('INSERT INTO partner_photos(report_id,mime,content) VALUES(?,?,?)',[(rep,m,b) for m,b in verified]);change(c,core,a,'Отчёт предоставлен',actor,'Версия отчёта '+str(v))
 else:raise core.APIError(404,'Маршрут не найден')
 return reply({'ok':True})
