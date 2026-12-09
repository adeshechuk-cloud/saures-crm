"""Management reporting on local CRM facts. No external AI or financial ledger."""
from datetime import date, datetime, timezone, timedelta
from urllib.parse import parse_qs
import re

def migrate(c):
 c.executescript('''
 CREATE TABLE IF NOT EXISTS analytics_plans(month TEXT PRIMARY KEY, target INTEGER NOT NULL CHECK(target>=0), actor_id INTEGER NOT NULL REFERENCES users(id), updated TEXT NOT NULL);
 CREATE INDEX IF NOT EXISTS analytics_order_created ON orders(created);
 CREATE INDEX IF NOT EXISTS analytics_call_occurred ON calls(occurred);
 CREATE INDEX IF NOT EXISTS analytics_assignment_assigned ON partner_assignments(assigned);
 ''')

def today(): return datetime.now(timezone.utc).date()
def date_range(core,q):
 try:
  a=date.fromisoformat(q.get('from',[today().replace(day=1).isoformat()])[0]); b=date.fromisoformat(q.get('to',[today().isoformat()])[0])
  if b<a or (b-a).days>3660: raise ValueError()
 except (ValueError,TypeError):core.require(False,400,'Укажите корректный период до 10 лет')
 return a.isoformat(),b.isoformat()

def summary(c,core,a,b):
 rows=core.rows; row=core.row; args=(a,b); cond="date(o.created) BETWEEN ? AND ? AND o.status!='Отменён'"
 orders=row(c,f'''SELECT count(*) orders,coalesce(sum(o.total),0) order_amount,coalesce(sum(o.delivery_fee),0) delivery_amount,coalesce(sum(f.paid),0) paid_snapshot,coalesce(sum(f.realized),0) realized_snapshot,count(f.order_id) finance_coverage FROM orders o LEFT JOIN unf_finance f ON f.order_id=o.id WHERE {cond}''',args)
 monthly=rows(c,f'''SELECT substr(o.created,1,7) month,count(*) orders,sum(o.total) amount FROM orders o WHERE {cond} GROUP BY month ORDER BY month''',args)
 products=rows(c,f'''SELECT i.product_id,p.sku,p.name,sum(i.quantity) quantity,sum(i.line_total) amount FROM order_items i JOIN orders o ON o.id=i.order_id JOIN products p ON p.id=i.product_id WHERE {cond} GROUP BY i.product_id ORDER BY amount DESC,i.product_id''',args)
 owners=rows(c,f'''SELECT u.id,u.name,count(o.id) orders,coalesce(sum(o.total),0) amount FROM orders o JOIN users u ON u.id=o.owner_id WHERE {cond} GROUP BY u.id ORDER BY amount DESC''',args)
 pipeline=rows(c,"SELECT pipeline,stage,count(*) count,sum(amount) amount FROM deals GROUP BY pipeline,stage ORDER BY pipeline,stage")
 forecast=row(c,"SELECT count(*) deals,coalesce(sum(amount),0) amount,coalesce(sum(amount*probability),0) weighted_bp FROM deals WHERE stage NOT IN ('Успешна','Проиграна','Отложена')")
 forecast['weighted']=(forecast.pop('weighted_bp')+50)//100
 calls=row(c,"SELECT count(*) total,coalesce(sum(direction='incoming'),0) incoming,coalesce(sum(direction='outgoing'),0) outgoing,coalesce(sum(outcome='missed'),0) missed,coalesce(sum(status='Принят'),0) applied FROM calls WHERE date(occurred) BETWEEN ? AND ?",args)
 dealer=rows(c,"""SELECT d.id,cl.name,count(x.id) assigned,coalesce(sum(x.status='Закрыта'),0) closed,coalesce(sum(x.status IN ('Отклонена','Отказ клиента','Отменена','Передана другому')),0) failed,coalesce(sum(x.active=1 AND ((x.status='Передана' AND x.accept_due<?) OR (x.status='Принята' AND x.contact_due<>'' AND x.contact_due<?))),0) overdue FROM dealers d JOIN clients cl ON cl.id=d.client_id LEFT JOIN partner_assignments x ON x.dealer_id=d.id AND date(x.assigned) BETWEEN ? AND ? GROUP BY d.id ORDER BY assigned DESC,d.id""",(core.now(),core.now(),a,b))
 for x in dealer:
  n=x['assigned'];x['open']=n-x['closed']-x['failed'];x['conversion']=round(100*x['closed']/n,1) if n else None; x['closed_conversion']=round(100*x['closed']/(x['closed']+x['failed']),1) if x['closed']+x['failed'] else None
  # Deliberately no rating for small or unfinished cohorts.
  x['rating']=x['closed_conversion'] if x['closed']+x['failed']>=5 else None
 quality=rows(c,"SELECT coalesce(d.model,'Не определена') model,count(t.id) tickets,sum(t.status NOT IN ('Решена','Закрыта')) active FROM service_tickets t LEFT JOIN service_devices d ON d.id=t.device_id WHERE date(t.created) BETWEEN ? AND ? GROUP BY coalesce(d.model,'Не определена') ORDER BY tickets DESC",args)
 tasks=rows(c,"SELECT u.id,u.name,count(t.id) total,coalesce(sum(t.status='Выполнена'),0) completed,coalesce(sum(t.status IN ('Открыта','В работе') AND t.due<>'' AND t.due<?),0) overdue FROM users u LEFT JOIN tasks t ON t.owner_id=u.id GROUP BY u.id ORDER BY u.id",(today().isoformat(),))
 plans=rows(c,"SELECT month,target FROM analytics_plans WHERE month BETWEEN substr(?,1,7) AND substr(?,1,7) ORDER BY month",args)
 # Plan/fact always compares full calendar months, not the selected partial period.
 for x in plans:
  x['actual']=row(c,"SELECT coalesce(sum(total),0) amount FROM orders WHERE status!='Отменён' AND substr(created,1,7)=?",(x['month'],))['amount'];x['completion']=round(100*x['actual']/x['target'],1) if x['target'] else None
 return dict(period={'from':a,'to':b,'timezone':'UTC'},basis='Когорта неотменённых заказов по дате создания; оплаты и реализации — текущие тестовые снимки этой когорты, не денежные потоки за период.',orders=orders,monthly=monthly,products=products,owners=owners,pipeline=pipeline,forecast=forecast,calls=calls,dealers=dealer,quality=quality,tasks=tasks,plans=plans)

def segments(c,core):
 data=core.rows(c,"""SELECT cl.id,cl.name,cl.city,d.id dealer_id,count(o.id) frequency,coalesce(sum(o.total),0) monetary,max(date(o.created)) last_order FROM clients cl LEFT JOIN dealers d ON d.client_id=cl.id LEFT JOIN orders o ON o.client_id=cl.id AND o.status!='Отменён' WHERE cl.merged_into IS NULL GROUP BY cl.id ORDER BY cl.id""")
 for x in data:
  r=(today()-date.fromisoformat(x['last_order'])).days if x['last_order'] else None;x['recency']=r
  x['segment']='Без заказов' if r is None else 'Активный' if r<=90 else 'Снижение активности' if r<=180 else 'Неактивный' if r<=365 else 'Давно неактивный'
 return data

def dispatch(h,c,u,path,method,p,core):
 prefix='/api/v1/analytics/'
 if not path.startswith(prefix):return False
 R=core.require;R(u['role']=='admin',403,'Управленческая аналитика доступна администратору');route=path[len(prefix):];q=parse_qs(p.query)
 def reply(x,s=200):c.commit();h.send(s,x);return True
 if route=='summary' and method=='GET':
  c.execute('BEGIN');return reply(summary(c,core,*date_range(core,q)))
 if route=='segments' and method=='GET':
  c.execute('BEGIN');return reply(segments(c,core))
 if route=='plan' and method=='POST':
  d=h.body();month=core.val(d,'month',7);target=d.get('target');R(re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])',month) and month[:4]!='0000',400,'Некорректный месяц');R(type(target) is int and 0<=target<=10**12,400,'Некорректная сумма в копейках');c.execute('INSERT INTO analytics_plans VALUES(?,?,?,?) ON CONFLICT(month) DO UPDATE SET target=excluded.target,actor_id=excluded.actor_id,updated=excluded.updated',(month,target,u['id'],core.now()));core.audit(c,u['id'],'set_plan','analytics',None,{'month':month,'target':target});return reply({'month':month,'target':target})
 if route=='reactivate' and method=='POST':
  d=h.body();cid=core.integer(d.get('client_id'));c.execute('BEGIN IMMEDIATE');s=next((x for x in segments(c,core) if x['id']==cid),None);R(s and s['dealer_id'] and s['recency'] is not None and s['recency']>180,409,'Только дилер без заказов более 180 дней');old=core.row(c,"SELECT id FROM tasks WHERE client_id=? AND title='Реактивация дилера' AND status IN ('Открыта','В работе')",(cid,));
  if old:return reply({'task_id':old['id'],'existing':True})
  owner=core.row(c,"SELECT u.id FROM clients cl JOIN users u ON u.id=cl.owner_id WHERE cl.id=? AND u.active=1 AND u.role IN ('admin','manager')",(cid,));tid=core.save(c,'tasks',dict(title='Реактивация дилера',client_id=cid,owner_id=owner['id'] if owner else u['id'],due=(today()+timedelta(days=1)).isoformat(),status='Открыта',notes='Нет заказов более 180 дней. Уточнить планы партнёра.'));core.audit(c,u['id'],'reactivate','tasks',tid,{'client_id':cid});return reply({'task_id':tid,'existing':False},201)
 if route=='ask' and method=='POST':
  d=h.body();question=core.val(d,'question',500);R(question,400,'Введите запрос');a,b=date_range(core,q);c.execute('BEGIN');s=summary(c,core,a,b);text=question.casefold();result={'mode':'rules','period':s['period'],'basis':s['basis'],'supported':True}
  # Whitelisted, read-only intents; no generated SQL or external AI.
  if any(k in text for k in ('реализац','выручк','прибыл','себестоим','задолжен')):result.update(supported=False,message='Нет достоверных проводок и дат реализации. Запросите отчёт по заказам или подключите 1С.')
  elif 'дилер' in text and any(k in text for k in ('не закуп','реактивац','неактив','без заказ')):result.update(message='Дилеры без неотменённых заказов более 180 дней (за всю историю).',rows=[x for x in segments(c,core) if x['dealer_id'] and x['recency'] is not None and x['recency']>180],basis='Дни от даты последнего заказа; не от даты оплаты или реализации.')
  elif 'звон' in text:result.update(message='Статистика звонков за выбранный период.',rows=[s['calls']],basis='Дата звонка UTC.')
  elif 'просроч' in text and 'задач' in text:result.update(message='Текущая просрочка задач по сотрудникам.',rows=s['tasks'],basis='Текущий снимок, не выбранный период.')
  elif 'сделк' in text or 'прогноз' in text:result.update(message='Текущий взвешенный прогноз открытых сделок, без отложенных.',rows=[s['forecast']],basis='Сумма × вероятность; не прогноз фактических реализаций.')
  elif 'заказ' in text and not any(k in text for k in ('товар','контроллер','артикул','модел')):result.update(message='Неотменённые заказы за выбранный период.',rows=s['monthly'])
  else:result.update(supported=False,message='Поддерживаются запросы: заказы по месяцам, неактивные дилеры, звонки, просроченные задачи, прогноз сделок. Для товаров используйте таблицу отчёта. Период выбирается отдельно в интерфейсе.')
  return reply(result)
 R(False,404,'Маршрут аналитики не найден')
