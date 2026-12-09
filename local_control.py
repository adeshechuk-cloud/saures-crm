"""Local demo deadline centre. No external calls, no scheduler, no schema changes."""
from datetime import datetime, timezone
import hashlib
import json
from urllib.parse import parse_qs

PAGE_SIZE = 25
OPEN = ('Открыта', 'В работе')


def revision(record, fields):
    return hashlib.sha256(json.dumps([record[k] for k in fields], ensure_ascii=False,
                                     separators=(',', ':')).encode()).hexdigest()


TASK_FIELDS = ('id', 'owner_id', 'client_id', 'title', 'due', 'status', 'updated')
DEAL_FIELDS = ('id', 'owner_id', 'client_id', 'stage', 'next_action', 'next_due', 'updated')


def task_row(c, core, ident):
    return core.row(c, 'SELECT * FROM tasks WHERE id=?', (ident,))


def deal_row(c, core, ident):
    return core.row(c, 'SELECT * FROM deals WHERE id=?', (ident,))


def linked(c, core, deal):
    # A completed/cancelled exact action remains evidence of the original task.
    # A different new action/date is a new intent; do not silently reopen old tasks.
    return core.row(c, '''SELECT t.id,t.status FROM tasks t JOIN deal_tasks l ON l.task_id=t.id
        WHERE l.deal_id=? AND t.client_id=? AND t.owner_id=? AND t.title=? AND t.due=?
        ORDER BY CASE WHEN t.status IN ('Открыта','В работе') THEN 0 ELSE 1 END,t.id DESC LIMIT 1''',
        (deal['id'],deal['client_id'],deal['owner_id'],deal['next_action'],deal['next_due']))


def eligible(deal, today):
    return deal['stage'] not in ('Успешна','Проиграна','Отложена') and bool(deal['next_action'] and deal['next_due'] and deal['next_due'] <= today)


def dispatch(h,c,u,path,method,p,core):
    if path not in ('/api/v1/local-control','/api/v1/local-control/action'):
        return False
    R=core.require
    R(core.row(c,'SELECT value FROM meta WHERE key="mode"')['value']=='demo',403,'Только демонстрационная база')
    R(u['role'] in ('admin','manager'),403,'Недостаточно прав')
    now=datetime.now(timezone.utc)
    today=now.date().isoformat()
    if path.endswith('/action'):
        R(method=='POST',405,'Метод не поддерживается')
        d=h.body()
        R(set(d)=={'kind','id','revision'},400,'Некорректные поля действия')
        kind=d['kind']; ident=core.integer(d['id']); rev=d['revision']
        R(kind in ('complete_task','deal_followup'),400,'Неизвестное действие')
        R(isinstance(rev,str) and len(rev)==64 and all(ch in '0123456789abcdef' for ch in rev),400,'Некорректная ревизия')
        c.execute('BEGIN IMMEDIATE')
        x=task_row(c,core,ident) if kind=='complete_task' else deal_row(c,core,ident)
        R(x and (u['role']=='admin' or x['owner_id']==u['id']),404,'Запись не найдена')
        if kind=='complete_task':
            # Idempotent replay, no extra audit entry. Never change cancelled records.
            if x['status']=='Выполнена':
                c.commit();h.send(200,{'task_id':ident,'result':'already_completed'});return True
            R(revision(x,TASK_FIELDS)==rev and x['status'] in OPEN and x['due'] and x['due']<=today,409,'Задача изменилась. Обновите список.')
            core.save(c,'tasks',{'status':'Выполнена'},ident)
            core.audit(c,u['id'],'complete','tasks',ident,{'source':'local-control'})
            result={'task_id':ident,'result':'completed'}
        else:
            R(revision(x,DEAL_FIELDS)==rev and eligible(x,today),409,'Сделка изменилась. Обновите список.')
            old=linked(c,core,x)
            if old:
                c.commit();h.send(200,{'task_id':old['id'],'result':'existing'});return True
            R(core.row(c,'SELECT id FROM users WHERE id=? AND active=1 AND role IN ("admin","manager")',(x['owner_id'],)),409,'Исполнитель недоступен')
            R(core.row(c,'SELECT id FROM clients WHERE id=? AND merged_into IS NULL',(x['client_id'],)),409,'Карточка клиента объединена')
            tid=core.save(c,'tasks',dict(title=x['next_action'],client_id=x['client_id'],owner_id=x['owner_id'],due=x['next_due'],status='Открыта',notes='Контроль сделки №'+str(ident)))
            c.execute('INSERT INTO deal_tasks VALUES(?,?)',(ident,tid))
            core.audit(c,u['id'],'create','tasks',tid,{'source':'local-control','deal_id':ident})
            result={'task_id':tid,'result':'created'}
        c.commit();h.send(200,result);return True
    R(method=='GET',405,'Метод не поддерживается')
    params=parse_qs(p.query,keep_blank_values=True)
    group=params.get('group',['tasks'])[0]
    R(group in ('tasks','deals','tickets'),400,'Неизвестная группа')
    try: page=int(params.get('page',['1'])[0])
    except ValueError: raise core.APIError(400,'Некорректная страница') from None
    R(1<=page<=100000,400,'Некорректная страница')
    own=' AND x.owner_id=?' if u['role']=='manager' else ''
    scope=(u['id'],) if own else ()
    specs={
      'tasks':('tasks',"x.status IN ('Открыта','В работе') AND x.due<>'' AND x.due<=?",today,'x.due'),
      'deals':('deals',"x.stage NOT IN ('Успешна','Проиграна','Отложена') AND x.next_action<>'' AND x.next_due<>'' AND x.next_due<=?",today,'x.next_due'),
      'tickets':('service_tickets',"x.status NOT IN ('Решена','Закрыта') AND x.first_response='' AND x.first_due<>'' AND x.first_due<?",now.isoformat(timespec='seconds'),'x.first_due')}
    # Consistent read snapshot: counts and page from the same SQLite transaction.
    c.execute('BEGIN')
    counts={k:c.execute(f'SELECT count(*) FROM {t} x WHERE {w}'+own,(a,*scope)).fetchone()[0] for k,(t,w,a,o) in specs.items()}
    t,w,a,o=specs[group]
    rs=core.rows(c,f'SELECT x.*,coalesce(cl.name,\'\') client_name,us.name owner_name FROM {t} x LEFT JOIN clients cl ON cl.id=x.client_id JOIN users us ON us.id=x.owner_id WHERE {w}'+own+f' ORDER BY {o},x.id LIMIT ? OFFSET ?',(a,*scope,PAGE_SIZE,(page-1)*PAGE_SIZE))
    items=[]
    for x in rs:
        r={k:x[k] for k in ('id','title','client_name','owner_name')}
        if group=='tasks':r.update(due=x['due'],status=x['status'],revision=revision(x,TASK_FIELDS))
        elif group=='deals':r.update(due=x['next_due'],status=x['stage'],next_action=x['next_action'],linked=linked(c,core,x),revision=revision(x,DEAL_FIELDS))
        else:r.update(due=x['first_due'],status=x['status'],priority=x['priority'])
        items.append(r)
    h.send(200,dict(group=group,page=page,size=PAGE_SIZE,total=counts[group],counts=counts,today=today,items=items,scope='own' if own else 'all'));return True
