"""Read-only printable quotation from the immutable saved commercial snapshot."""
from datetime import date
from html import escape
import re, json, hashlib


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS local_quote_revisions(
      source_id INTEGER PRIMARY KEY REFERENCES quotes(id),
      new_id INTEGER NOT NULL UNIQUE REFERENCES quotes(id),
      request_hash TEXT NOT NULL, created TEXT NOT NULL)""")


def valid_snapshot(q, items):
    return (type(q['total']) is int and 0 <= q['total'] <= 10**13 and 1 <= len(items) <= 100
            and all(type(i[k]) is int for i in items for k in ('quantity','unit_price','discount_bp','line_total'))
            and all(0 < i['quantity'] <= 10000 and i['unit_price'] >= 0 and 0 <= i['discount_bp'] <= 10000
                    and i['line_total'] == (i['unit_price']*i['quantity']*(10000-i['discount_bp'])+5000)//10000 for i in items)
            and sum(i['line_total'] for i in items)==q['total'])


def money(cents):
    return f'{cents//100:,}'.replace(',', '\u00a0') + f',{cents%100:02d} ₽'


def percent(bp):
    return f'{bp//100},{bp%100:02d} %'


def render(q, items, today):
    def e(v): return escape(str(v), quote=True)
    warning = 'ДЕМОНСТРАЦИОННЫЙ ДОКУМЕНТ · НЕ ДЛЯ ОТПРАВКИ'
    state = q['status'] + (' · срок действия истёк' if q['valid_until'] < today else '')
    lines = ''.join(f'<tr><td>{n}</td><td>{e(i["name"])}<small>{e(i["sku"])}</small></td><td class="num">{i["quantity"]}</td><td class="num">{money(i["unit_price"])}</td><td class="num">{percent(i["discount_bp"])}</td><td class="num">{money(i["line_total"])}</td></tr>' for n,i in enumerate(items,1))
    return f'''<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>SAURES КП №{q['id']} / v{q['version']}</title><link rel="stylesheet" href="/quote-print.css"></head><body><main><header><img src="/brand-logo.png" alt="SAURES"><div>КОММЕРЧЕСКОЕ ПРЕДЛОЖЕНИЕ<br>№ {q['id']} · версия {q['version']}<br>{e(q['created'][:10])}</div></header><p class="warning">{warning}</p><h1>{e(q['title'])}</h1><p class="client">{e(q['client_snapshot'])}</p><p class="meta">Действует до {e(q['valid_until'])} · {e(state)}</p><h2>1. Спецификация оборудования</h2><table><thead><tr><th>№</th><th>Наименование / артикул</th><th>Кол-во</th><th>Цена</th><th>Скидка</th><th>Сумма</th></tr></thead><tbody>{lines}</tbody></table><p class="total">Итого: {money(q['total'])}</p><h2>2. Коммерческие условия</h2><p class="terms">{e(q['terms'] or 'Не указаны')}</p><p class="meta">Стоимость воспроизводится из сохранённой версии КП. НДС, доставка и дополнительные услуги не выделяются, если они не зафиксированы в условиях. Цены демонстрационные.</p><footer>SAURES · www.saures.ru<br>Демонстрационная CRM · печатная версия документа</footer><p class="screen-only">Для сохранения PDF используйте меню браузера «Печать» (Ctrl+P) → «Сохранить как PDF».</p></main></body></html>'''


def dispatch(h,c,u,path,method,p,core):
    m=re.fullmatch(r'/api/v1/local-documents/quotes/(\d+)/(print|versions|revise)',path)
    if not m:return False
    R=core.require
    action=m[2]
    R(method==('POST' if action=='revise' else 'GET'),405,'Метод не поддерживается')
    R(core.row(c,'SELECT value FROM meta WHERE key="mode"')['value']=='demo',403,'Только демонстрационная база')
    R(u['role'] in ('admin','manager'),403,'Недостаточно прав')
    d=h.body() if action=='revise' else None
    c.execute('BEGIN IMMEDIATE' if action=='revise' else 'BEGIN')
    q=core.row(c,'SELECT q.*,d.owner_id deal_owner,d.stage deal_stage,d.client_id deal_client FROM quotes q JOIN deals d ON d.id=q.deal_id WHERE q.id=?',(int(m[1]),))
    R(q,404,'КП не найдено');core.check_owner(u,q['deal_owner'])
    if action=='versions':
        data=core.rows(c,'SELECT q.id,q.version,q.title,q.total,q.valid_until,q.status,q.order_id,q.created,r.source_id FROM quotes q LEFT JOIN local_quote_revisions r ON r.new_id=q.id WHERE q.deal_id=? ORDER BY q.version DESC LIMIT 100',(q['deal_id'],))
        total=c.execute('SELECT count(*) FROM quotes WHERE deal_id=?',(q['deal_id'],)).fetchone()[0]
        h.send(200,{'items':data,'total':total});return True
    items=core.rows(c,'SELECT * FROM quote_items WHERE quote_id=? ORDER BY id',(q['id'],))
    R(valid_snapshot(q,items),409,'Нарушена целостность спецификации')
    if action=='print':
        h.send(200,render(q,items,date.today().isoformat()).encode('utf-8'),'text/html; charset=utf-8');return True
    R(set(d)=={'valid_until','terms'},400,'Укажите срок и условия новой редакции')
    valid=d['valid_until'];terms=d['terms']
    R(isinstance(valid,str) and len(valid)==10 and isinstance(terms,str) and len(terms)<=5000,400,'Некорректные срок или условия')
    try: R(date.fromisoformat(valid).isoformat()==valid,400,'Некорректная дата')
    except ValueError: raise core.APIError(400,'Некорректная дата') from None
    digest=hashlib.sha256(json.dumps([valid,terms],ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
    existing=core.row(c,'SELECT * FROM local_quote_revisions WHERE source_id=?',(q['id'],))
    if existing:
        R(existing['request_hash']==digest,409,'Редакция уже создана с другими условиями')
        h.send(200,{'id':existing['new_id'],'duplicate':True});return True
    R(valid>=date.today().isoformat(),400,'Срок КП истёк')
    R(q['deal_stage'] not in ('Успешна','Проиграна'),409,'Сделка закрыта')
    core.accessible_client(c,u,q['deal_client'])
    R(q['status'] in ('Готово','На согласовании','Отклонено') and not q['order_id'],409,'КП нельзя заменить')
    latest=c.execute('SELECT max(version) FROM quotes WHERE deal_id=?',(q['deal_id'],)).fetchone()[0]
    R(q['version']==latest,409,'Откройте последнюю версию КП')
    from crm_v5 import DISCOUNT_LIMIT
    new_status='На согласовании' if any(i['discount_bp']>DISCOUNT_LIMIT for i in items) else 'Готово'
    new_id=core.save(c,'quotes',dict(deal_id=q['deal_id'],version=latest+1,client_snapshot=q['client_snapshot'],title=q['title'],tier=q['tier'],total=q['total'],valid_until=valid,terms=terms,status=new_status,owner_id=u['id']))
    keys=('product_id','sku','name','quantity','unit_price','discount_bp','line_total')
    c.executemany('INSERT INTO quote_items(quote_id,product_id,sku,name,quantity,unit_price,discount_bp,line_total) VALUES(?,?,?,?,?,?,?,?)',[(new_id,*[i[k] for k in keys]) for i in items])
    core.save(c,'quotes',{'status':'Заменено'},q['id'])
    c.execute('INSERT INTO local_quote_revisions VALUES(?,?,?,?)',(q['id'],new_id,digest,core.now()))
    core.audit(c,u['id'],'revise','quotes',new_id,{'source_id':q['id'],'version':latest+1})
    c.commit();h.send(201,{'id':new_id,'duplicate':False});return True
