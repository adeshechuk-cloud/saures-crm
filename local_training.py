"""Demo-only training roster. Completion records are not official certificates."""
import re, unicodedata
from datetime import date, datetime, timezone

EVENT_STATES=('Подготовка','Регистрация','Завершено','Отменено')
TRANSITIONS={'Подготовка':('Регистрация','Отменено'),'Регистрация':('Завершено','Отменено')}
PART_STATES=('Зарегистрирован','Присутствовал','Не явился','Отменён')

def migrate(c):
    c.executescript('''
    CREATE TABLE IF NOT EXISTS local_training_events(id INTEGER PRIMARY KEY,title TEXT NOT NULL,event_date TEXT NOT NULL,place TEXT NOT NULL,capacity INTEGER NOT NULL CHECK(capacity BETWEEN 1 AND 1000),status TEXT NOT NULL,revision INTEGER NOT NULL DEFAULT 1,created TEXT NOT NULL,updated TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS local_training_people(id INTEGER PRIMARY KEY,event_id INTEGER NOT NULL REFERENCES local_training_events(id),dealer_id INTEGER NOT NULL REFERENCES dealers(id),name TEXT NOT NULL,name_key TEXT NOT NULL,position TEXT NOT NULL,status TEXT NOT NULL,completion INTEGER NOT NULL DEFAULT 0 CHECK(completion IN (0,1)),revision INTEGER NOT NULL DEFAULT 1,created TEXT NOT NULL,updated TEXT NOT NULL,UNIQUE(event_id,dealer_id,name_key));
    ''')

def dispatch(h,c,u,path,method,p,core):
    if not path.startswith('/api/v1/local-training'):return False
    R=core.require;R(u['role']=='admin',403,'Только администратор');R(core.row(c,'SELECT value FROM meta WHERE key="mode"')['value']=='demo',403,'Только демонстрационная база')
    m=re.fullmatch(r'/api/v1/local-training(?:/(\d+)(?:/people(?:/(\d+))?)?)?',path);R(m,404,'Маршрут не найден');eid=int(m[1]) if m[1] else None;pid=int(m[2]) if m[2] else None
    def reply(x,status=200):c.commit();h.send(status,x);return True
    def event():
        x=core.row(c,'SELECT * FROM local_training_events WHERE id=?',(eid,));R(x,404,'Мероприятие не найдено');return x
    def detail():
        x=event();x['people']=core.rows(c,'SELECT p.id,p.event_id,p.dealer_id,p.name,p.position,p.status,p.completion,p.revision,cl.name dealer_name FROM local_training_people p JOIN dealers d ON d.id=p.dealer_id JOIN clients cl ON cl.id=d.client_id WHERE p.event_id=? ORDER BY p.id',(eid,));return x
    if method=='GET':
        R(not path.endswith('/people') and not pid,405,'Метод не поддерживается')
        if eid:return reply(detail())
        return reply(core.rows(c,"SELECT e.*, (SELECT count(*) FROM local_training_people p WHERE p.event_id=e.id AND p.status!='Отменён') registered FROM local_training_events e ORDER BY e.event_date DESC,e.id DESC LIMIT 200"))
    R(method=='POST',405,'Метод не поддерживается');d=h.body();c.execute('BEGIN IMMEDIATE')
    if not eid:
        R(set(d)=={'title','event_date','place','capacity'},400,'Некорректные поля');title=core.val(d,'title');place=core.val(d,'place');day=core.val(d,'event_date',10);cap=d['capacity'];R(title and place and type(cap) is int and 1<=cap<=1000,400,'Заполните название, место и вместимость (1–1000)')
        try:R(date.fromisoformat(day).isoformat()==day,400,'Некорректная дата')
        except ValueError:raise core.APIError(400,'Некорректная дата') from None
        eid=core.save(c,'local_training_events',dict(title=title,event_date=day,place=place,capacity=cap,status='Подготовка'));core.audit(c,u['id'],'create','local_training_events',eid,{});return reply(detail(),201)
    x=event()
    if pid:
        R(set(d)=={'revision','status','completion'},400,'Некорректные поля');r=core.row(c,'SELECT * FROM local_training_people WHERE event_id=? AND id=?',(eid,pid));R(r,404,'Участник не найден');R(type(d['revision']) is int and d['revision']==r['revision'],409,'Запись изменилась');status=core.enum(d['status'],PART_STATES);complete=d['completion'];R(type(complete) is bool,400,'Некорректный результат')
        R(x['status'] in ('Регистрация','Завершено'),409,'Мероприятие закрыто для редактирования');R(r['status']!='Отменён' or status=='Отменён',409,'Регистрация отменена');R(status not in ('Присутствовал','Не явился') or x['event_date']<=datetime.now(timezone.utc).date().isoformat(),409,'Мероприятие ещё не состоялось');R(not complete or (x['status']=='Завершено' and status=='Присутствовал'),409,'Подтверждение обучения только после мероприятия и присутствия');R(x['status']!='Завершено' or status!='Зарегистрирован',409,'Укажите факт участия')
        core.save(c,'local_training_people',dict(status=status,completion=int(complete),revision=r['revision']+1),pid);core.audit(c,u['id'],'attendance','local_training_people',pid,{'event_id':eid,'status':status,'completion':complete});return reply(detail())
    if path.endswith('/people'):
        R(set(d)=={'dealer_id','name','position'},400,'Некорректные поля');R(x['status']=='Регистрация',409,'Регистрация не открыта');did=core.integer(d['dealer_id']);R(core.row(c,"SELECT d.id FROM dealers d JOIN clients cl ON cl.id=d.client_id WHERE d.id=? AND cl.merged_into IS NULL",(did,)),404,'Дилер не найден');name=core.val(d,'name');pos=core.val(d,'position');R(name,400,'Укажите ФИО');nk=' '.join(unicodedata.normalize('NFKC',name).casefold().split());R(not core.row(c,'SELECT id FROM local_training_people WHERE event_id=? AND dealer_id=? AND name_key=?',(eid,did,nk)),409,'Участник уже зарегистрирован');R(c.execute("SELECT count(*) FROM local_training_people WHERE event_id=? AND status!='Отменён'",(eid,)).fetchone()[0]<x['capacity'],409,'Свободных мест нет');pid=core.save(c,'local_training_people',dict(event_id=eid,dealer_id=did,name=name,name_key=nk,position=pos,status='Зарегистрирован'));core.audit(c,u['id'],'register','local_training_people',pid,{'event_id':eid});return reply(detail(),201)
    R(set(d)=={'revision','status'},400,'Некорректные поля');R(type(d['revision']) is int and d['revision']==x['revision'],409,'Мероприятие изменилось');status=core.enum(d['status'],EVENT_STATES);R(status in TRANSITIONS.get(x['status'],()),409,'Недопустимый переход');R(status!='Завершено' or x['event_date']<=datetime.now(timezone.utc).date().isoformat(),409,'Мероприятие ещё не состоялось');core.save(c,'local_training_events',dict(status=status,revision=x['revision']+1),eid);core.audit(c,u['id'],'transition','local_training_events',eid,{'status':status});return reply(detail())
