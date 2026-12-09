"""Demo project registry, scoped cohort reports and transactional follow-up batches."""
import re
from datetime import date, datetime, timezone
from urllib.parse import parse_qs
import local_control as control

STAGES=('Подготовка','Проектирование','Согласование','Реализация','Завершён','Отменён')
DIRECTIONS=('B2B','ЖКХ','Проекты')

def migrate(c):
    c.executescript('''
    CREATE TABLE IF NOT EXISTS local_projects(id INTEGER PRIMARY KEY, client_id INTEGER NOT NULL REFERENCES clients(id), title TEXT NOT NULL, direction TEXT NOT NULL CHECK(direction IN ('B2B','ЖКХ','Проекты')), stage TEXT NOT NULL CHECK(stage IN ('Подготовка','Проектирование','Согласование','Реализация','Завершён','Отменён')), sites INTEGER NOT NULL CHECK(sites>=0), target_date TEXT NOT NULL, notes TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1, created TEXT NOT NULL, updated TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS local_project_deals(project_id INTEGER NOT NULL REFERENCES local_projects(id),deal_id INTEGER NOT NULL UNIQUE REFERENCES deals(id),PRIMARY KEY(project_id,deal_id));
    CREATE INDEX IF NOT EXISTS local_projects_client ON local_projects(client_id);
    ''')

def project_scope(u):
    return ('cl.merged_into IS NULL AND cl.owner_id=?',(u['id'],)) if u['role']=='manager' else ('cl.merged_into IS NULL',())

def get_project(c,core,u,pid):
    scope,args=project_scope(u)
    x=core.row(c,'SELECT p.*,cl.name client_name FROM local_projects p JOIN clients cl ON cl.id=p.client_id WHERE p.id=? AND '+scope,(pid,*args))
    core.require(x,404,'Проект не найден');return x

def project_deals(c,core,u,p):
    scope,args=core.owner_scope(u,'d.owner_id')
    return core.rows(c,'SELECT d.id,d.title,d.stage,d.amount,d.next_due FROM local_project_deals l JOIN deals d ON d.id=l.deal_id WHERE l.project_id=? AND d.client_id=? AND '+scope+' ORDER BY d.id DESC',(p['id'],p['client_id'],*args))

def payload(core,d):
    R=core.require
    title=core.val(d,'title');R(title,400,'Укажите название проекта')
    direction=core.enum(d.get('direction'),DIRECTIONS);stage=core.enum(d.get('stage'),STAGES)
    sites=d.get('sites');R(type(sites) is int and 0<=sites<=100000,400,'Некорректное число объектов')
    target=core.val(d,'target_date',10)
    if target:
        try: R(date.fromisoformat(target).isoformat()==target,400,'Некорректная дата')
        except ValueError: raise core.APIError(400,'Некорректная дата') from None
    return dict(title=title,direction=direction,stage=stage,sites=sites,target_date=target,notes=core.val(d,'notes',5000))

def report(c,core,u,params):
    from crm_v9 import date_range
    a,b=date_range(core,params);scope,args=core.owner_scope(u,'o.owner_id');ds,da=core.owner_scope(u,'d.owner_id');ps,pa=project_scope(u)
    c.execute('BEGIN')
    orders=core.rows(c,"SELECT o.source,count(*) count,coalesce(sum(o.total),0) amount,coalesce(sum(o.delivery_fee),0) delivery FROM orders o WHERE date(o.created) BETWEEN ? AND ? AND o.status!='Отменён' AND "+scope+' GROUP BY o.source ORDER BY o.source',(a,b,*args))
    deals=core.rows(c,'SELECT d.pipeline,d.stage,count(*) count,coalesce(sum(d.amount),0) amount FROM deals d WHERE date(d.created) BETWEEN ? AND ? AND '+ds+' GROUP BY d.pipeline,d.stage ORDER BY d.pipeline,d.stage',(a,b,*da))
    projects=core.rows(c,'SELECT p.direction,p.stage,count(*) count,coalesce(sum(p.sites),0) sites FROM local_projects p JOIN clients cl ON cl.id=p.client_id WHERE date(p.created) BETWEEN ? AND ? AND '+ps+' GROUP BY p.direction,p.stage ORDER BY p.direction,p.stage',(a,b,*pa))
    return dict(period={'from':a,'to':b},scope='own' if u['role']=='manager' else 'all',orders=orders,deals=deals,projects=projects,basis='Дата создания UTC; текущие статусы записей за выбранный период. Суммы заказов не являются выручкой; суммы сделок не являются оплатами. Число объектов — плановое.')

def batch(c,core,u,d):
    R=core.require;items=d.get('items');R(set(d)=={'items'} and isinstance(items,list) and 1<=len(items)<=20,400,'Выберите от 1 до 20 сделок')
    checked=[];seen=set();today=datetime.now(timezone.utc).date().isoformat()
    c.execute('BEGIN IMMEDIATE')
    for item in items:
        R(isinstance(item,dict) and set(item)=={'id','revision'},400,'Некорректная запись')
        ident=core.integer(item['id']);R(ident not in seen,400,'Повтор сделки');seen.add(ident)
        x=control.deal_row(c,core,ident);R(x and (u['role']=='admin' or x['owner_id']==u['id']),404,'Сделка не найдена')
        R(control.revision(x,control.DEAL_FIELDS)==item['revision'] and control.eligible(x,today),409,'Сделка изменилась. Обновите список.')
        R(core.row(c,'SELECT id FROM users WHERE id=? AND active=1 AND role IN ("admin","manager")',(x['owner_id'],)),409,'Исполнитель недоступен')
        core.accessible_client(c,u,x['client_id']);checked.append(x)
    out=[]
    for x in checked:
        old=control.linked(c,core,x)
        if old:out.append(dict(deal_id=x['id'],task_id=old['id'],result='existing'));continue
        tid=core.save(c,'tasks',dict(title=x['next_action'],client_id=x['client_id'],owner_id=x['owner_id'],due=x['next_due'],status='Открыта',notes='Контроль сделки №'+str(x['id'])))
        c.execute('INSERT INTO deal_tasks VALUES(?,?)',(x['id'],tid));core.audit(c,u['id'],'create','tasks',tid,{'source':'local-control-batch','deal_id':x['id']});out.append(dict(deal_id=x['id'],task_id=tid,result='created'))
    return dict(items=out,created=sum(x['result']=='created' for x in out))

def dispatch(h,c,u,path,method,p,core):
    if not (path in ('/api/v1/local-report','/api/v1/local-report.xlsx') or path=='/api/v1/local-control/batch' or path.startswith('/api/v1/local-projects')):return False
    R=core.require;R(core.row(c,'SELECT value FROM meta WHERE key="mode"')['value']=='demo',403,'Только демонстрационная база');R(u['role'] in ('admin','manager'),403,'Недостаточно прав')
    def reply(x,status=200):c.commit();h.send(status,x);return True
    if path in ('/api/v1/local-report','/api/v1/local-report.xlsx'):
        R(method=='GET',405,'Метод не поддерживается');d=report(c,core,u,parse_qs(p.query))
        if path.endswith('.xlsx'):
            import local_report_xlsx as xlsx
            try: data=xlsx.build(d)
            except ValueError as e:raise core.APIError(422,str(e)) from None
            c.commit();h.send(200,data,xlsx.MIME);return True
        return reply(d)
    if path=='/api/v1/local-control/batch':
        R(method=='POST',405,'Метод не поддерживается');return reply(batch(c,core,u,h.body()))
    m=re.fullmatch(r'/api/v1/local-projects(?:/(\d+)(?:/deals)?)?',path);R(m,404,'Маршрут не найден');pid=int(m[1]) if m[1] else None
    if method=='GET':
        R(not path.endswith('/deals'),405,'Метод не поддерживается')
        if pid:
            x=get_project(c,core,u,pid);x['deals']=project_deals(c,core,u,x);return reply(x)
        q=parse_qs(p.query);scope,args=project_scope(u);stage=q.get('stage',[''])[0];R(not stage or stage in STAGES,400,'Неизвестная стадия')
        try: page=int(q.get('page',['1'])[0])
        except ValueError:raise core.APIError(400,'Некорректная страница') from None
        R(1<=page<=100000,400,'Некорректная страница');base=' FROM local_projects p JOIN clients cl ON cl.id=p.client_id WHERE '+scope
        if stage:base+=' AND p.stage=?';args=(*args,stage)
        c.execute('BEGIN');total=c.execute('SELECT count(*)'+base,args).fetchone()[0]
        items=core.rows(c,'SELECT p.*,cl.name client_name'+base+' ORDER BY p.id DESC LIMIT 50 OFFSET ?',(*args,(page-1)*50));return reply(dict(items=items,page=page,total=total,size=50))
    R(method=='POST',405,'Метод не поддерживается');d=h.body();c.execute('BEGIN IMMEDIATE')
    if not pid:
        R(set(d)=={'client_id','title','direction','stage','sites','target_date','notes'},400,'Некорректные поля');cid=core.integer(d['client_id']);core.accessible_client(c,u,cid);x=payload(core,d);R(x['stage'] not in STAGES[-2:],400,'Нельзя создать закрытый проект');pid=core.save(c,'local_projects',dict(x,client_id=cid));core.audit(c,u['id'],'create','local_projects',pid,{});return reply(get_project(c,core,u,pid),201)
    x=get_project(c,core,u,pid);R(type(d.get('revision')) is int and d['revision']==x['revision'],409,'Проект изменился. Обновите карточку.');R(x['stage'] not in STAGES[-2:],409,'Проект закрыт')
    if path.endswith('/deals'):
        R(set(d)=={'revision','deal_id'},400,'Некорректные поля');did=core.integer(d['deal_id']);deal=control.deal_row(c,core,did);R(deal and deal['client_id']==x['client_id'] and (u['role']=='admin' or deal['owner_id']==u['id']),404,'Сделка не найдена');R(deal['pipeline'] in DIRECTIONS,400,'Сделка другого направления')
        old=core.row(c,'SELECT project_id FROM local_project_deals WHERE deal_id=?',(did,));R(not old or old['project_id']==pid,409,'Сделка уже связана с проектом')
        if old:return reply(x)
        c.execute('INSERT INTO local_project_deals VALUES(?,?)',(pid,did));core.save(c,'local_projects',{'revision':x['revision']+1},pid);core.audit(c,u['id'],'link','local_projects',pid,{'deal_id':did})
    else:
        R(set(d)=={'revision','title','direction','stage','sites','target_date','notes'},400,'Некорректные поля');core.save(c,'local_projects',dict(payload(core,d),revision=x['revision']+1),pid);core.audit(c,u['id'],'update','local_projects',pid,{})
    return reply(get_project(c,core,u,pid))
