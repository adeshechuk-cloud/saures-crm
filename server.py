"""SAURES CRM 0.1.0 — dependency-free local alpha. Python 3.10+."""
import crm_v2, crm_v3, crm_v4, crm_v5, crm_v6, crm_v7, crm_v8, crm_v9, crm_v10, crm_v12, crm_v13
import local_training, local_projects, local_dashboard, local_search, local_control, local_documents, local_notifications, local_pricing
import argparse, csv, hashlib, hmac, json, os, re, secrets, sqlite3, sys
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from http.cookies import SimpleCookie

ROOT=Path(__file__).resolve().parent
DB=ROOT/'data'/'crm.sqlite3'
VERSION='0.13.0-alpha'
SCHEMA='''
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, login TEXT UNIQUE NOT NULL, password TEXT NOT NULL, name TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','manager','viewer')), active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), csrf TEXT NOT NULL, expires TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS clients(id INTEGER PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, city TEXT NOT NULL DEFAULT '', phone TEXT NOT NULL DEFAULT '', email TEXT NOT NULL DEFAULT '', inn TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'Потенциальный', notes TEXT NOT NULL DEFAULT '', owner_id INTEGER REFERENCES users(id), created TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS dealers(id INTEGER PRIMARY KEY, client_id INTEGER NOT NULL UNIQUE REFERENCES clients(id), work TEXT NOT NULL DEFAULT '', discount TEXT NOT NULL DEFAULT '', messenger TEXT NOT NULL DEFAULT '', on_site INTEGER NOT NULL DEFAULT 0, website TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'Потенциальный', notes TEXT NOT NULL DEFAULT '', created TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY, title TEXT NOT NULL, client_id INTEGER REFERENCES clients(id), owner_id INTEGER NOT NULL REFERENCES users(id), due TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'Открыта', notes TEXT NOT NULL DEFAULT '', created TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id), action TEXT NOT NULL, entity TEXT NOT NULL, entity_id INTEGER, detail TEXT NOT NULL, created TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS clients_inn ON clients(inn);
CREATE INDEX IF NOT EXISTS tasks_owner ON tasks(owner_id,status,due);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
'''

def now(): return datetime.now(timezone.utc).isoformat(timespec='seconds')
def password_hash(password,salt=None):
    salt=salt or secrets.token_hex(16)
    return salt+':'+hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),310000).hex()
def check_password(password,stored): return hmac.compare_digest(password_hash(password,stored.split(':')[0]),stored)
@contextmanager
def connect():
    DB.parent.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(DB,timeout=10); c.row_factory=sqlite3.Row; c.execute('PRAGMA foreign_keys=ON'); c.execute('PRAGMA busy_timeout=10000')
    try:
        with c: yield c
    finally: c.close()
def rows(c,sql,args=()): return [dict(r) for r in c.execute(sql,args)]
def row(c,sql,args=()):
    r=c.execute(sql,args).fetchone(); return dict(r) if r else None
def audit(c,user,action,entity,eid,detail): c.execute('INSERT INTO audit(user_id,action,entity,entity_id,detail,created) VALUES(?,?,?,?,?,?)',(user,action,entity,eid,json.dumps(detail,ensure_ascii=False),now()))
def init(demo=False,admin_password=None):
    with connect() as c:
        c.execute('PRAGMA journal_mode=WAL'); c.executescript(SCHEMA); crm_v2.migrate(c); crm_v3.migrate(c); crm_v4.migrate(c); crm_v5.migrate(c); crm_v6.migrate(c); crm_v7.migrate(c); crm_v8.migrate(c); crm_v9.migrate(c); crm_v12.migrate(c); crm_v13.migrate(c); local_notifications.migrate(c); local_documents.migrate(c); local_pricing.migrate(c); local_projects.migrate(c); local_training.migrate(c)
        existing=row(c,'SELECT value FROM meta WHERE key=?',('mode',))
        if existing and existing['value']!=('demo' if demo else 'local'): raise RuntimeError('Режим базы не совпадает. Используйте другой --db.')
        if existing:
            if demo:crm_v3.seed(c,sys.modules[__name__]);crm_v5.seed(c,sys.modules[__name__]);crm_v6.seed(c,sys.modules[__name__]);crm_v7.seed(c,sys.modules[__name__]);crm_v8.seed(c,sys.modules[__name__]);crm_v12.seed(c,sys.modules[__name__])
            return
        if not demo and (not admin_password or len(admin_password)<12): raise RuntimeError('Первый запуск: задайте SAURES_ADMIN_PASSWORD (от 12 символов).')
        c.execute('INSERT INTO meta VALUES(?,?)',('mode','demo' if demo else 'local'))
        c.execute('INSERT INTO users(login,password,name,role) VALUES(?,?,?,?)',('admin',password_hash('DemoAdmin!2026' if demo else admin_password),'Администратор','admin'))
        if not demo:return
        for login,pw,name,role in [('manager','DemoManager!2026','Менеджер продаж','manager'),('viewer','DemoViewer!2026','Наблюдатель','viewer')]:c.execute('INSERT INTO users(login,password,name,role) VALUES(?,?,?,?)',(login,password_hash(pw),name,role))
        cities=['Москва','Санкт-Петербург','Казань','Екатеринбург','Нижний Новгород','Краснодар','Новосибирск','Костанай']
        for i in range(1,81):
            org=i<=40; name=f'Демо-компания {i:03d}' if org else f'Демо-клиент {i:03d}'
            cur=c.execute('INSERT INTO clients(name,kind,city,email,status,notes,owner_id,created,updated) VALUES(?,?,?,?,?,?,?,?,?)',(name,'Организация' if org else 'Физлицо',cities[(i-1)%len(cities)],f'client{i}@example.invalid',['Активный','Потенциальный','Неактивный'][i%3],'Синтетическая запись',2,now(),now()))
            if i<=20:c.execute('INSERT INTO dealers(client_id,work,discount,messenger,status,notes,created,updated) VALUES(?,?,?,?,?,?,?,?)',(cur.lastrowid,['Монтаж','Интеграция','Продажа'][i%3],f'{i%3+1} колонка','Не указан',['Активный','Потенциальный','Неактивный'][i%3],'Демонстрационные данные',now(),now()))
            if i<=36:c.execute('INSERT INTO tasks(title,client_id,owner_id,due,status,created,updated) VALUES(?,?,?,?,?,?,?)',(['Связаться с клиентом','Уточнить требования','Подготовить предложение'][i%3],cur.lastrowid,2,(datetime.now(timezone.utc)+timedelta(days=i%9-3)).date().isoformat(),'Выполнена' if i%5==0 else 'Открыта',now(),now()))
        audit(c,1,'seed','system',None,{'demo':True});crm_v3.seed(c,sys.modules[__name__]);crm_v5.seed(c,sys.modules[__name__]);crm_v6.seed(c,sys.modules[__name__]);crm_v7.seed(c,sys.modules[__name__]);crm_v8.seed(c,sys.modules[__name__]);crm_v12.seed(c,sys.modules[__name__])

class APIError(Exception):
    def __init__(self,status,message): self.status=status; self.message=message

def require(ok,status,message):
    if not ok: raise APIError(status,message)

def val(data,key,maxlen=250,default=''):
    v=data.get(key,default); require(isinstance(v,str),400,f'Некорректное поле: {key}'); v=v.strip(); require(len(v)<=maxlen,400,f'Слишком длинное поле: {key}'); return v

def integer(v):
    require(isinstance(v,int) and not isinstance(v,bool) and v>0,400,'Некорректный ID'); return v

def enum(v,options): require(v in options,400,'Недопустимое значение'); return v

def owner_scope(user, column):
    """SQL predicate for a trusted, fixed owner column; bind the user ID."""
    return (column+'=?',(user['id'],)) if user['role']=='manager' else ('1=1',())

def check_owner(user, owner_id):
    require(user['role']!='manager' or owner_id==user['id'],404,'Запись не найдена')

def accessible_client(c,user,cid):
    r=row(c,'SELECT * FROM clients WHERE id=? AND merged_into IS NULL',(cid,))
    require(r,404,'Клиент не найден');check_owner(user,r['owner_id']);return r

def check_assignment(user,owner_id):
    require(user['role']!='manager' or owner_id==user['id'],403,'Назначение другому сотруднику доступно администратору')

STATUSES=['Потенциальный','Активный','Неактивный','Приостановлен']

def normalized_phone(v):
    digits=re.sub(r'\D','',v); return '7'+digits[1:] if len(digits)==11 and digits.startswith('8') else digits
def client_payload(c,d,existing=None):
    x={**(existing or {}),**d}; name=val(x,'name'); require(name,400,'Укажите имя или название')
    kind=enum(val(x,'kind',30,'Организация'),['Организация','ИП','Физлицо'])
    inn=val(x,'inn',12); require(not inn or (inn.isdigit() and len(inn) in (10,12)),400,'ИНН должен содержать 10 или 12 цифр')
    phone=val(x,'phone',40); email=val(x,'email',254).lower(); require(not email or re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',email),400,'Некорректная электронная почта')
    for r in c.execute('SELECT id,inn,phone,email FROM clients WHERE merged_into IS NULL'):
        if existing and r['id']==existing['id']:continue
        if (inn and inn==r['inn']) or (email and email==r['email'].lower()) or (len(normalized_phone(phone))>=7 and normalized_phone(phone)==normalized_phone(r['phone'])):raise APIError(409,'Возможный дубль. Обратитесь к администратору для сверки.')
    return dict(name=name,kind=kind,city=val(x,'city'),phone=phone,email=email,inn=inn,status=enum(val(x,'status',40,'Потенциальный'),STATUSES),notes=val(x,'notes',5000),**{k:val(x,k,500,default) for k,default in crm_v2.CLIENT_EXTRA.items()})

def save(c,table,data,eid=None):
    data={**data,'updated':now()}
    if eid is None:
        data['created']=now(); keys=list(data); return c.execute(f'INSERT INTO {table}({",".join(keys)}) VALUES({",".join("?" for k in keys)})',list(data.values())).lastrowid
    c.execute(f'UPDATE {table} SET '+','.join(k+'=?' for k in data)+' WHERE id=?',(*data.values(),eid)); return eid

class Handler(BaseHTTPRequestHandler):
    server_version='SAURES-CRM/0.13'
    def log_message(self,fmt,*args):
        if sys.stderr is not None: print(f'{self.address_string()} {fmt%args}',file=sys.stderr)
    def send(self,status,data,ctype='application/json; charset=utf-8',cookie=None):
        b=json.dumps(data,ensure_ascii=False).encode() if ctype.startswith('application/json') else data
        self.send_response(status); self.send_header('Content-Type',ctype); self.send_header('Content-Length',str(len(b))); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('Referrer-Policy','no-referrer'); self.send_header('X-Frame-Options','DENY'); self.send_header('Content-Security-Policy',"default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if cookie:self.send_header('Set-Cookie',cookie)
        self.end_headers(); self.wfile.write(b)
    def body(self):
        try:
            n=int(self.headers.get('Content-Length','0')); require(0<n<=100000,400,'Некорректный размер запроса'); d=json.loads(self.rfile.read(n)); require(isinstance(d,dict),400,'Ожидается объект JSON'); return d
        except (ValueError,UnicodeError):raise APIError(400,'Некорректный JSON')
    def token(self):
        try:
            ck=SimpleCookie(self.headers.get('Cookie','')); return ck['saures_session'].value if 'saures_session' in ck else ''
        except Exception:return ''
    def dispatch(self):
        p=urlparse(self.path); path=p.path; method=self.command
        if not path.startswith('/api/'):
            require(method=='GET',405,'Метод не поддерживается'); files={'/quote-print.css':('quote-print.css','text/css; charset=utf-8'),'/brand-logo.png':('brand-logo.png','image/png'),'/brand-icon.webp':('brand-icon.webp','image/webp'),'/':('index.html','text/html; charset=utf-8'),'/app.js':('app.js','application/javascript; charset=utf-8'),'/style.css':('style.css','text/css; charset=utf-8'),'/partner':('partner.html','text/html; charset=utf-8'),'/partner.js':('partner.js','application/javascript; charset=utf-8'),'/client':('client.html','text/html; charset=utf-8'),'/client.js':('client.js','application/javascript; charset=utf-8'),'/manifest.webmanifest':('manifest.webmanifest','application/manifest+json'),'/icon.svg':('icon.svg','image/svg+xml'),'/icon-192.png':('icon-192.png','image/png'),'/icon-512.png':('icon-512.png','image/png'),'/pwa.js':('pwa.js','application/javascript; charset=utf-8'),'/sw.js':('sw.js','application/javascript; charset=utf-8')}; require(path in files,404,'Не найдено'); f,ct=files[path]; return self.send(200,(ROOT/'web'/f).read_bytes(),ct)
        with connect() as c:
            if path.startswith('/api/v1/customer/'):return crm_v12.portal(self,c,path,method,p,sys.modules[__name__])
            if path.startswith('/api/v1/partner/'):return crm_v6.portal(self,c,path,method,p,sys.modules[__name__])
            if path=='/api/v1/health' and method=='GET':return self.send(200,{'status':'ok','version':VERSION})
            if path=='/api/v1/auth/login' and method=='POST':
                d=self.body(); login=val(d,'login',100); pw=d.get('password',''); require(isinstance(pw,str) and len(pw)<=250,400,'Некорректный пароль'); u=crm_v13.authenticate_password(self,c,login,pw,sys.modules[__name__])
                u=crm_v13.check_login(c,u,d,sys.modules[__name__]); token=secrets.token_urlsafe(32); csrf=secrets.token_urlsafe(32); c.execute('DELETE FROM sessions WHERE expires<?',(now(),)); c.execute('INSERT INTO sessions VALUES(?,?,?,?)',(hashlib.sha256(token.encode()).hexdigest(),u['id'],csrf,(datetime.now(timezone.utc)+timedelta(hours=8)).isoformat(timespec='seconds'))); audit(c,u['id'],'login','user',u['id'],{}); c.commit(); return self.send(200,{'id':u['id'],'name':u['name'],'role':u['role'],'csrf':csrf},cookie=f'saures_session={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=28800')
            tok=hashlib.sha256(self.token().encode()).hexdigest(); u=row(c,'SELECT u.id,u.name,u.role,s.csrf FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.expires>? AND u.active=1',(tok,now())); require(u,401,'Войдите в систему')
            if method!='GET':require(hmac.compare_digest(self.headers.get('X-CSRF-Token',''),u['csrf']),403,'Недействительный защитный токен')
            if path=='/api/v1/auth/me' and method=='GET':return self.send(200,{**u,'mode':row(c,'SELECT value FROM meta WHERE key="mode"')['value'],'deployment':'staging-https' if hasattr(self.server,'public_host') else 'local-test'})
            if path=='/api/v1/auth/logout' and method=='POST':c.execute('DELETE FROM sessions WHERE token=?',(tok,));c.commit();return self.send(200,{'ok':True},cookie='saures_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0')
            if crm_v13.dispatch(self,c,u,path,method,p,sys.modules[__name__]):return
            if crm_v12.internal(self,c,u,path,method,p,sys.modules[__name__]):return
            if crm_v10.dispatch(self,c,u,path,method,p,sys.modules[__name__]):return
            if crm_v9.dispatch(self,c,u,path,method,p,sys.modules[__name__]):return
            if crm_v8.dispatch(self,c,u,path,method,p,sys.modules[__name__]):return
            if crm_v7.dispatch(self,c,u,path,method,p,sys.modules[__name__]):return
            if crm_v6.dispatch(self,c,u,path,method,p,sys.modules[__name__]):return
            if crm_v5.dispatch(self,c,u,path,method,p,sys.modules[__name__]):return
            if crm_v4.dispatch(self,c,u,path,method,p,sys.modules[__name__]):return
            if crm_v3.dispatch(self,c,u,path,method,p,sys.modules[__name__]):return
            if crm_v2.dispatch(self,c,u,path,method,p,sys.modules[__name__]):return
            if local_training.dispatch(self,c,u,path,method,p,sys.modules[__name__]):return
            if local_projects.dispatch(self,c,u,path,method,p,sys.modules[__name__]):return
            if local_pricing.dispatch(self,c,u,path,method,p,sys.modules[__name__]):return
            if local_documents.dispatch(self,c,u,path,method,p,sys.modules[__name__]):return
            if local_notifications.dispatch(self,c,u,path,method,p,sys.modules[__name__]):return
            if local_control.dispatch(self,c,u,path,method,p,sys.modules[__name__]):return
            if path=='/api/v1/local-search' and method=='GET':
                require(row(c,'SELECT value FROM meta WHERE key="mode"')['value']=='demo',403,'Только демонстрационная база')
                try: result=local_search.search(c,u,parse_qs(p.query).get('q',[''])[0])
                except ValueError as e: raise APIError(400,str(e)) from None
                return self.send(200,result)
            if path=='/api/v1/local-dashboard' and method=='GET':
                require(row(c,'SELECT value FROM meta WHERE key="mode"')['value']=='demo',403,'Только демонстрационная база')
                return self.send(200,local_dashboard.snapshot(c,u))
            if path=='/api/v1/dashboard' and method=='GET':
                q=lambda sql,args=():c.execute(sql,args).fetchone()[0]
                scope,args=owner_scope(u,'owner_id');ds,da=owner_scope(u,'c.owner_id')
                return self.send(200,{'clients':q('SELECT count(*) FROM clients WHERE merged_into IS NULL AND '+scope,args),'dealers':q('SELECT count(*) FROM dealers d JOIN clients c ON c.id=d.client_id WHERE c.merged_into IS NULL AND '+ds,da),'tasks':q('SELECT count(*) FROM tasks WHERE status="Открыта" AND '+scope,args),'overdue':q('SELECT count(*) FROM tasks WHERE status IN ("Открыта","В работе") AND due<>"" AND due<? AND '+scope,(datetime.now(timezone.utc).date().isoformat(),*args)),'cities':rows(c,'SELECT city,count(*) AS total FROM clients WHERE merged_into IS NULL AND '+scope+' GROUP BY city ORDER BY total DESC LIMIT 8',args),'recent':rows(c,'SELECT id,name,city,status FROM clients WHERE merged_into IS NULL AND '+scope+' ORDER BY id DESC LIMIT 5',args)})
            if path=='/api/v1/users' and method=='GET':return self.send(200,rows(c,'SELECT '+('id,login,name,role,active' if u['role']=='admin' else 'id,name,role,active')+' FROM users ORDER BY id'))
            if path=='/api/v1/audit' and method=='GET':require(u['role']=='admin',403,'Только администратор');return self.send(200,rows(c,'SELECT a.*,u.name AS actor FROM audit a LEFT JOIN users u ON a.user_id=u.id ORDER BY a.id DESC LIMIT 100'))
            if path=='/api/v1/integrations' and method=='GET':return self.send(200,[{'name':n,'status':'Не подключено','mode':'disabled'} for n in ['1С:УНФ 3.0','1С-Битрикс','SAURES Cloud','Почта','Телефония','СДЭК']])
            m=re.fullmatch(r'/api/v1/(clients|dealers|tasks)(?:/(\d+))?',path); require(m,404,'Маршрут не найден'); table=m[1]; eid=int(m[2]) if m[2] else None
            joins={'clients':'SELECT c.* FROM clients c','dealers':'SELECT d.*,c.name,c.city,c.phone,c.email FROM dealers d JOIN clients c ON c.id=d.client_id','tasks':'SELECT t.*,c.name AS client_name,u.name AS owner_name FROM tasks t LEFT JOIN clients c ON c.id=t.client_id JOIN users u ON u.id=t.owner_id'}; alias={'clients':'c','dealers':'d','tasks':'t'}[table]
            scope,args=owner_scope(u,'t.owner_id' if table=='tasks' else 'c.owner_id')
            if table in ('clients','dealers'):scope+=' AND c.merged_into IS NULL'
            if method=='GET':
                if eid:
                    r=row(c,joins[table]+f' WHERE {alias}.id=? AND '+scope,(eid,*args)); require(r,404,'Запись не найдена');return self.send(200,r)
                q=parse_qs(p.query).get('q',[''])[0].casefold()[:250]; data=rows(c,joins[table]+' WHERE '+scope+f' ORDER BY {alias}.id DESC',args); data=[r for r in data if not q or q in ' '.join(str(v) for v in r.values()).casefold()]; 
                params=parse_qs(p.query); status=params.get('status',[''])[0]; data=[r for r in data if not status or r.get('status')==status]; sort=params.get('sort',[''])[0];
                if sort in ('name','city','status'):data.sort(key=lambda r:str(r.get(sort,'')).casefold())
                if 'page' in params:
                    try:page=max(1,int(params['page'][0]));size=min(100,max(1,int(params.get('size',['50'])[0])))
                    except ValueError:raise APIError(400,'Некорректная пагинация')
                    return self.send(200,{'items':data[(page-1)*size:page*size],'total':len(data),'page':page,'size':size})
                return self.send(200,data[:1000])
            require(method in ('POST','PATCH') and ((method=='PATCH')==bool(eid)),405,'Метод не поддерживается'); require(u['role'] in ('admin','manager'),403,'Недостаточно прав'); d=self.body(); c.execute('BEGIN IMMEDIATE'); old=row(c,f'SELECT * FROM {table} WHERE id=?',(eid,)) if eid else None; require(not eid or old,404,'Запись не найдена')
            if old:
                if table=='dealers':accessible_client(c,u,old['client_id'])
                else:check_owner(u,old['owner_id'])
            x={**(old or {}),**d}
            if table=='clients':
                require(not old or not old['merged_into'],409,'Карточка объединена');payload=client_payload(c,d,old)
                owner=x.get('owner_id',u['id']);check_assignment(u,owner)
                if owner is not None:require(row(c,'SELECT id FROM users WHERE id=? AND active=1 AND role IN ("admin","manager")',(integer(owner),)),400,'Исполнитель не найден')
                payload['owner_id']=owner
            elif table=='dealers':
                cid=integer(x.get('client_id')); accessible_client(c,u,cid); require(not old or cid==old['client_id'],400,'Нельзя сменить контрагента дилера'); require(not row(c,'SELECT id FROM dealers WHERE client_id=? AND id<>?',(cid,eid or 0)),409,'Дилер уже существует'); on=x.get('on_site',0); require(on in (0,1,False,True),400,'Некорректное значение'); payload=dict(client_id=cid,work=val(x,'work'),discount=val(x,'discount'),messenger=val(x,'messenger'),on_site=int(on),website=val(x,'website'),status=enum(val(x,'status',40,'Потенциальный'),STATUSES),notes=val(x,'notes',5000))
            else:
                title=val(x,'title');require(title,400,'Введите название задачи'); cid=x.get('client_id') or None; owner=integer(x.get('owner_id',u['id']));check_assignment(u,owner);require(row(c,'SELECT id FROM users WHERE id=? AND active=1',(owner,)),400,'Исполнитель не найден');require(not old or cid==old['client_id'],400,'Смена клиента существующей задачи запрещена');
                if cid and not old:accessible_client(c,u,integer(cid))
                due=val(x,'due',10)
                if due:
                    try:require(datetime.strptime(due,'%Y-%m-%d').date().isoformat()==due,400,'Некорректный срок')
                    except ValueError:raise APIError(400,'Некорректный срок')
                payload=dict(title=title,client_id=cid,owner_id=owner,due=due,status=enum(val(x,'status',40,'Открыта'),['Открыта','В работе','Выполнена','Отменена']),notes=val(x,'notes',5000))
            rid=save(c,table,payload,eid); audit(c,u['id'],'update' if eid else 'create',table,rid,{'fields':[k for k in payload if not old or old.get(k)!=payload[k]]});result=row(c,joins[table]+f' WHERE {alias}.id=?',(rid,));c.commit();return self.send(200 if eid else 201,result)
    def run_request(self):
        try:self.dispatch()
        except APIError as e:self.send(e.status,{'error':e.message})
        except sqlite3.IntegrityError:self.send(409,{'error':'Конфликт данных'})
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception as e:
            if sys.stderr is not None: print(type(e).__name__,str(e),file=sys.stderr)
            self.send(500,{'error':'Внутренняя ошибка сервера'})
    do_GET=do_POST=do_PATCH=run_request

if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--demo',action='store_true');p.add_argument('--port',type=int,default=8765);p.add_argument('--db',type=Path);p.add_argument('--container-demo',action='store_true');a=p.parse_args();
    if a.container_demo and not a.demo:p.error('--container-demo requires --demo')
    DB=a.db or ROOT/'data'/('demo.sqlite3' if a.demo else 'crm.sqlite3');init(a.demo,os.environ.get('SAURES_ADMIN_PASSWORD'));print(f'SAURES CRM {VERSION}: http://127.0.0.1:{a.port}',flush=True);ThreadingHTTPServer(('0.0.0.0' if a.container_demo else '127.0.0.1',a.port),Handler).serve_forever()
