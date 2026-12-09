"""Client-scoped portal with demo-only support intake."""
import hashlib, hmac, secrets, json, re
from http.cookies import SimpleCookie
from datetime import datetime, timezone, timedelta

def migrate(c):
    c.executescript('''
    CREATE TABLE IF NOT EXISTS client_accounts(id INTEGER PRIMARY KEY, client_id INTEGER NOT NULL REFERENCES clients(id), login TEXT NOT NULL UNIQUE, password TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
    CREATE TABLE IF NOT EXISTS client_sessions(token TEXT PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES client_accounts(id), csrf TEXT NOT NULL, expires TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS customer_ticket_receipts(account_id INTEGER NOT NULL REFERENCES client_accounts(id),request_key TEXT NOT NULL,payload_hash TEXT NOT NULL,ticket_id INTEGER NOT NULL UNIQUE REFERENCES service_tickets(id),created TEXT NOT NULL,PRIMARY KEY(account_id,request_key));
    ''')

def stamp(hours=0): return (datetime.now(timezone.utc)+timedelta(hours=hours)).isoformat(timespec='seconds')
def seed(c,s):
    if s.row(c,"SELECT 1 FROM meta WHERE key='client_portal_seed'"): return
    for n,r in enumerate(s.rows(c,'SELECT DISTINCT client_id FROM orders ORDER BY client_id LIMIT 2'),1):
        c.execute('INSERT INTO client_accounts(client_id,login,password) VALUES(?,?,?)',(r['client_id'],f'customer{n}',s.password_hash('DemoClient!2026')))
    c.execute("INSERT INTO meta VALUES('client_portal_seed','1')")

def internal(h,c,u,path,method,p,s):
    if path!='/api/v1/admin/client-accounts':return False
    s.require(u['role']=='admin',403,'Только администратор')
    if method=='GET':
        h.send(200,s.rows(c,'SELECT a.id,a.client_id,a.login,a.active,c.name AS client_name FROM client_accounts a JOIN clients c ON c.id=a.client_id ORDER BY a.id'));return True
    s.require(method=='POST',405,'Метод не поддерживается');d=h.body();action=d.get('action')
    if action=='create':
        cid=s.integer(d.get('client_id'));login=s.val(d,'login',100);pw=s.val(d,'password',250)
        s.require(login and len(pw)>=12,400,'Логин и пароль от 12 символов обязательны');s.require(s.row(c,'SELECT id FROM clients WHERE id=? AND merged_into IS NULL',(cid,)),404,'Клиент не найден')
        aid=c.execute('INSERT INTO client_accounts(client_id,login,password) VALUES(?,?,?)',(cid,login,s.password_hash(pw))).lastrowid
    elif action=='disable':
        aid=s.integer(d.get('id'));s.require(s.row(c,'SELECT id FROM client_accounts WHERE id=?',(aid,)),404,'Аккаунт не найден');c.execute('UPDATE client_accounts SET active=0 WHERE id=?',(aid,));c.execute('DELETE FROM client_sessions WHERE account_id=?',(aid,))
    else: raise s.APIError(400,'Неизвестная операция')
    s.audit(c,u['id'],action,'client_accounts',aid,{});c.commit();h.send(200,{'id':aid});return True

def portal(h,c,path,method,p,s):
    route=path.removeprefix('/api/v1/customer/')
    if route=='login' and method=='POST':
        d=h.body();login=s.val(d,'login',100);pw=s.val(d,'password',250)
        a=s.row(c,'SELECT a.* FROM client_accounts a JOIN clients cl ON cl.id=a.client_id WHERE a.login=? AND a.active=1 AND cl.merged_into IS NULL',(login,))
        s.require(a and s.check_password(pw,a['password']),401,'Неверный логин или пароль')
        tok=secrets.token_urlsafe(32);csrf=secrets.token_urlsafe(32);c.execute('DELETE FROM client_sessions WHERE expires<?',(stamp(),));c.execute('INSERT INTO client_sessions VALUES(?,?,?,?)',(hashlib.sha256(tok.encode()).hexdigest(),a['id'],csrf,stamp(8)));c.commit();return h.send(200,{'ok':True},cookie=f'saures_customer={tok}; HttpOnly; SameSite=Strict; Path=/api/v1/customer/; Max-Age=28800')
    try: tok=SimpleCookie(h.headers.get('Cookie',''))['saures_customer'].value
    except (KeyError,ValueError):tok=''
    key=hashlib.sha256(tok.encode()).hexdigest()
    a=s.row(c,'SELECT a.id,a.client_id,cl.name,cs.csrf FROM client_sessions cs JOIN client_accounts a ON a.id=cs.account_id JOIN clients cl ON cl.id=a.client_id WHERE cs.token=? AND cs.expires>? AND a.active=1 AND cl.merged_into IS NULL',(key,stamp()));s.require(a,401,'Войдите в личный кабинет')
    if method!='GET':s.require(hmac.compare_digest(h.headers.get('X-CSRF-Token',''),a['csrf']),403,'Недействительный защитный токен')
    if route=='logout' and method=='POST':
        c.execute('DELETE FROM client_sessions WHERE token=?',(key,));c.commit();return h.send(200,{'ok':True},cookie='saures_customer=; HttpOnly; SameSite=Strict; Path=/api/v1/customer/; Max-Age=0')
    if route=='tickets/create' and method=='POST':
        s.require(s.row(c,'SELECT value FROM meta WHERE key="mode"')['value']=='demo',403,'Только демонстрационная база')
        d=h.body();s.require(set(d)=={'request_key','title','description','category'},400,'Некорректные поля обращения')
        rk=d['request_key'];s.require(isinstance(rk,str) and re.fullmatch(r'[0-9a-f]{32}',rk),400,'Некорректный ключ запроса')
        from crm_v8 import CATEGORIES, SLA
        title=s.val(d,'title');description=s.val(d,'description',5000);category=s.enum(d['category'],CATEGORIES);s.require(title and description,400,'Заполните тему и описание')
        fingerprint=hashlib.sha256(json.dumps([title,description,category],ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
        c.execute('BEGIN IMMEDIATE')
        # Revalidate session after acquiring the write lock (revocation and client merge).
        a=s.row(c,'SELECT a.id,a.client_id,cl.owner_id FROM client_sessions cs JOIN client_accounts a ON a.id=cs.account_id JOIN clients cl ON cl.id=a.client_id WHERE cs.token=? AND cs.expires>? AND a.active=1 AND cl.merged_into IS NULL',(key,stamp()));s.require(a,401,'Войдите в личный кабинет')
        old=s.row(c,'SELECT payload_hash,ticket_id FROM customer_ticket_receipts WHERE account_id=? AND request_key=?',(a['id'],rk))
        if old:
            s.require(old['payload_hash']==fingerprint,409,'Запрос уже использован для другого обращения');c.commit();return h.send(200,{'id':old['ticket_id'],'result':'existing'})
        cutoff=(datetime.now(timezone.utc)-timedelta(hours=1)).isoformat(timespec='seconds')
        s.require(c.execute('SELECT count(*) FROM customer_ticket_receipts WHERE account_id=? AND created>=?',(a['id'],cutoff)).fetchone()[0]<10,429,'Лимит обращений за час')
        owner=s.row(c,'SELECT id FROM users WHERE id=? AND active=1 AND role IN ("admin","manager")',(a['owner_id'],)) or s.row(c,'SELECT id FROM users WHERE active=1 AND role="admin" ORDER BY id LIMIT 1');s.require(owner,409,'Нет доступного ответственного')
        due=(datetime.now(timezone.utc)+timedelta(minutes=SLA['P3'])).isoformat(timespec='seconds')
        tid=s.save(c,'service_tickets',dict(client_id=a['client_id'],object_id=None,device_id=None,owner_id=owner['id'],call_id=None,title=title,description=description,category=category,priority='P3',status='Новая',first_due=due))
        c.execute('INSERT INTO customer_ticket_receipts VALUES(?,?,?,?,?)',(a['id'],rk,fingerprint,tid,stamp()))
        # Portal identity is not a staff identity. Record the system action without impersonation.
        s.audit(c,None,'customer_create','service_tickets',tid,{'account_id':a['id'],'assigned_to':owner['id']});c.commit();return h.send(201,{'id':tid,'result':'created'})
    s.require(method=='GET',405,'Метод не поддерживается');cid=a['client_id']
    if route=='me':return h.send(200,{'name':a['name'],'csrf':a['csrf'],'can_create_ticket':s.row(c,'SELECT value FROM meta WHERE key="mode"')['value']=='demo'})
    if route=='orders':return h.send(200,s.rows(c,'SELECT id,status,payment,shipping,total,created FROM orders WHERE client_id=? ORDER BY id DESC LIMIT 200',(cid,)))
    if route=='installations':return h.send(200,s.rows(c,'SELECT id,title,status,created FROM partner_requests WHERE client_id=? ORDER BY id DESC LIMIT 200',(cid,)))
    if route=='tickets':return h.send(200,s.rows(c,'SELECT id,title,status,created FROM service_tickets WHERE client_id=? ORDER BY id DESC LIMIT 200',(cid,)))
    raise s.APIError(404,'Маршрут не найден')
