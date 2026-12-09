"""Personal, read-only deadline feed with per-user acknowledgement. Demo only."""
from datetime import datetime, timezone
from urllib.parse import parse_qs
import hashlib, json

SIZE=30
KINDS=('task','deal','ticket')


def migrate(c):
    c.execute('''CREATE TABLE IF NOT EXISTS local_notification_reads(
        user_id INTEGER NOT NULL REFERENCES users(id), kind TEXT NOT NULL CHECK(kind IN ('task','deal','ticket')),
        source_id INTEGER NOT NULL, revision TEXT NOT NULL, read_at TEXT NOT NULL,
        PRIMARY KEY(user_id,kind,source_id))''')


def feed_sql():
    return '''SELECT 'task' kind,id,title,due,status,updated FROM tasks
      WHERE owner_id=? AND status IN ('Открыта','В работе') AND due<>'' AND due<=?
      UNION ALL SELECT 'deal',id,title,next_due,stage,updated FROM deals
      WHERE owner_id=? AND stage NOT IN ('Успешна','Проиграна','Отложена') AND next_due<>'' AND next_action<>'' AND next_due<=?
      UNION ALL SELECT 'ticket',id,title,first_due,status,updated FROM service_tickets
      WHERE owner_id=? AND status NOT IN ('Решена','Закрыта') AND first_response='' AND first_due<>'' AND first_due<?'''


def revision(r):
    return hashlib.sha256(json.dumps([r[k] for k in ('kind','id','title','due','status','updated')],ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def dispatch(h,c,u,path,method,p,core):
    if path not in ('/api/v1/local-notifications','/api/v1/local-notifications/read'):return False
    R=core.require
    R(core.row(c,'SELECT value FROM meta WHERE key="mode"')['value']=='demo',403,'Только демонстрационная база')
    R(u['role'] in ('admin','manager'),403,'Недостаточно прав')
    uid=u['id'];now=datetime.now(timezone.utc);today=now.date().isoformat();args=(uid,today,uid,today,uid,now.isoformat(timespec='seconds'));sql=feed_sql()
    if path.endswith('/read'):
        R(method=='POST',405,'Метод не поддерживается');d=h.body();R(set(d)=={'kind','id','revision'},400,'Некорректные поля');ident=core.integer(d['id']);kind=d['kind'];R(kind in KINDS,400,'Неизвестный тип');R(isinstance(d['revision'],str) and len(d['revision'])==64,400,'Некорректная ревизия')
        c.execute('BEGIN IMMEDIATE');r=core.row(c,'SELECT * FROM ('+sql+') WHERE kind=? AND id=?',(*args,kind,ident));R(r,404,'Уведомление не найдено');rev=revision(r);R(rev==d['revision'],409,'Уведомление изменилось. Обновите список.')
        c.execute('''INSERT INTO local_notification_reads VALUES(?,?,?,?,?) ON CONFLICT(user_id,kind,source_id) DO UPDATE SET revision=excluded.revision,read_at=excluded.read_at WHERE revision<>excluded.revision''',(uid,kind,ident,rev,core.now()));c.commit();h.send(200,{'read':True});return True
    R(method=='GET',405,'Метод не поддерживается')
    try:page=int(parse_qs(p.query).get('page',['1'])[0])
    except ValueError:raise core.APIError(400,'Некорректная страница') from None
    R(1<=page<=100000,400,'Некорректная страница');c.execute('BEGIN');total=c.execute('SELECT count(*) FROM ('+sql+')',args).fetchone()[0]
    data=core.rows(c,'SELECT f.*,r.revision read_revision FROM ('+sql+') f LEFT JOIN local_notification_reads r ON r.user_id=? AND r.kind=f.kind AND r.source_id=f.id ORDER BY f.due,f.kind,f.id LIMIT ? OFFSET ?',(*args,uid,SIZE,(page-1)*SIZE));out=[]
    for r in data:
        rev=revision(r);out.append({**{k:r[k] for k in ('kind','id','title','due','status')},'revision':rev,'read':r['read_revision']==rev})
    h.send(200,dict(items=out,total=total,page=page,size=SIZE));return True
