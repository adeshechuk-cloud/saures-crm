"""Demo-only owner self-service: own agreed prices and upcoming training.
Never exposes other dealers or changes agreements. Partner CSRF checked by portal.
"""
from datetime import datetime, timezone
from urllib.parse import parse_qs
import re, unicodedata
import local_pricing

def dispatch(h,c,u,route,method,p,core):
    if route!='pricing' and route!='training' and not route.startswith('training/'):return False
    R=core.require;local_pricing.demo(c,core);R(u['role']=='owner',403,'Только руководитель дилера')
    R(method in ('GET','POST'),405,'Метод не поддерживается')
    c.execute('BEGIN IMMEDIATE' if method=='POST' else 'BEGIN')
    dealer=core.row(c,'SELECT d.id,d.client_id,d.status FROM dealers d JOIN clients cl ON cl.id=d.client_id WHERE d.id=? AND cl.merged_into IS NULL',(u['dealer_id'],));R(dealer,403,'Профиль дилера недоступен')
    def reply(x,status=200):c.commit();h.send(status,x);return True
    if route=='pricing':
        R(method=='GET',405,'Метод не поддерживается');R(dealer['status']=='Активный',403,'Нет активного дилерского профиля')
        terms=local_pricing.profile(c,dealer['client_id'],core);prices=[]
        # Only the effective price, never other columns or other customers' conditions.
        for pr in core.rows(c,'SELECT id,sku,name,retail,active FROM products WHERE active=1 ORDER BY name,id'):
            x=local_pricing.effective(c,dealer['client_id'],pr,core,terms)
            if x:prices.append(dict(sku=pr['sku'],name=pr['name'],price=x['price'],source=x['source']))
        return reply(dict(column_no=terms['column_no'],items=prices,basis='Демонстрационные договорные цены. Не счёт и не резерв оборудования.'))
    today=datetime.now(timezone.utc).date().isoformat()
    if route=='training':
        R(method=='GET',405,'Метод не поддерживается')
        events=core.rows(c,"SELECT e.id,e.title,e.event_date,e.place,e.capacity-(SELECT count(*) FROM local_training_people p WHERE p.event_id=e.id AND p.status!='Отменён') free FROM local_training_events e WHERE e.status='Регистрация' AND e.event_date>=? ORDER BY e.event_date,e.id LIMIT 200",(today,))
        history=core.rows(c,"SELECT p.id,p.event_id,p.name,p.position,p.status,p.completion,e.title,e.event_date FROM local_training_people p JOIN local_training_events e ON e.id=p.event_id WHERE p.dealer_id=? ORDER BY e.event_date DESC,p.id DESC LIMIT 200",(dealer['id'],))
        return reply(dict(events=events,history=history))
    m=re.fullmatch(r'training/(\d{1,18})/register',route);R(m,404,'Маршрут не найден');R(method=='POST',405,'Метод не поддерживается')
    eid=int(m[1]);d=h.body();R(set(d)=={'name','position'},400,'Некорректные поля');R(dealer['status']=='Активный',403,'Нет активного дилерского профиля')
    name=core.val(d,'name');pos=core.val(d,'position');R(name,400,'Укажите ФИО');nk=' '.join(unicodedata.normalize('NFKC',name).casefold().split())
    event=core.row(c,'SELECT * FROM local_training_events WHERE id=?',(eid,));R(event and event['status']=='Регистрация' and event['event_date']>=today,409,'Регистрация недоступна')
    old=core.row(c,'SELECT id,position,status FROM local_training_people WHERE event_id=? AND dealer_id=? AND name_key=?',(eid,dealer['id'],nk))
    if old:
        R(old['position']==pos and old['status']=='Зарегистрирован',409,'Участник уже зарегистрирован или запись изменена');return reply(dict(id=old['id'],result='existing'))
    R(c.execute("SELECT count(*) FROM local_training_people WHERE event_id=? AND status!='Отменён'",(eid,)).fetchone()[0]<event['capacity'],409,'Свободных мест нет')
    pid=core.save(c,'local_training_people',dict(event_id=eid,dealer_id=dealer['id'],name=name,name_key=nk,position=pos,status='Зарегистрирован'))
    core.audit(c,None,'partner_register','local_training_people',pid,{'event_id':eid,'partner_user_id':u['id'],'dealer_id':dealer['id']})
    return reply(dict(id=pid,result='created'),201)
