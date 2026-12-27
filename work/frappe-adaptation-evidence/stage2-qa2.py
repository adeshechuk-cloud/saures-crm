"""Local stage 2 acceptance checks. Run in the existing QA Playwright venv.
Only --seed creates synthetic tasks, with a persistent state file to avoid repeats.
Only --restart compares a prior browser snapshot after restarting the site.
"""
import argparse
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal
from importlib.metadata import version
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import quote, urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright, expect

HERE = Path(os.environ['SAURES_QA_STATE']).resolve()
PRIVATE = Path(os.environ['SAURES_QA_PRIVATE']).resolve()
REPO = Path(__file__).resolve().parents[2]
BASE = 'http://127.0.0.1:18800'
API = '/api/method/'
DASH = API + 'crm.api.dashboard.get_dashboard'
CHART = API + 'crm.api.dashboard.get_chart'
CP, LEAD, DEAL, TASK, PRODUCT = 'Saures Counterparty', 'CRM Lead', 'CRM Deal', 'CRM Task', 'CRM Product'
KEY = 'custom_saures_pipeline'
STATE = HERE / 'qa2-state.json'
RESULT = HERE / 'qa2-result.json'
SNAPSHOT = HERE / 'qa2-before.json'
CREDENTIALS = {row['role']:row for row in json.loads((PRIVATE/'qa-users.json').read_text())}
CREDENTIALS['Administrator'] = dict(email='Administrator', password=(PRIVATE/'synthetic-admin-password.txt').read_text().strip())
CREDENTIALS['Other'] = json.loads((PRIVATE/'stage4-scope-private.json').read_text())
IDS = json.loads((PRIVATE/'qa-stage4-ids.json').read_text())
RESULTS = {}
OUTBOUND = set()
ARGS = argparse.ArgumentParser()
ARGS.add_argument('--seed', action='store_true')
ARGS.add_argument('--restart', action='store_true')
ARGS.add_argument('--only', nargs='+', type=int)
args = ARGS.parse_args()


def record(number, status, detail):
    key = f'UI-{number:02d}'
    RESULTS[key] = dict(status=status, detail=detail)
    print(key, status, detail, flush=True)


def check(number, fn):
    if args.only and number not in args.only:
        return
    try:
        info = fn()
        if number == 19 and RESULTS.get('UI-19',{}).get('status') == 'PARTIAL':
            return
        if number != 27 or args.restart:
            record(number, 'PASS', info or 'Проверено')
    except Exception as e:
        # Never emit request headers, browser traces or credentials.
        import traceback
        loc = traceback.extract_tb(e.__traceback__)
        line = [f.lineno for f in loc if f.filename == __file__][-1]
        reason = type(e).__name__ + f' L{line}'
        if isinstance(e, AssertionError) and str(e).startswith(('HTTP ', 'Ожидалось ', 'Нет ', 'Ширина ')):
            reason += ' ' + str(e)[:160]
        record(number, 'FAIL' if isinstance(e, AssertionError) else 'BLOCKED', reason)


def resource(dt, name=None):
    return '/api/resource/' + quote(dt) + ('/' + quote(str(name), safe='') if name else '')


def get(ctx, path, **params):
    r = ctx.request.get(BASE + path, params=params, max_redirects=0)
    assert r.ok, f'HTTP {r.status} {path}'
    data = r.json()
    return data.get('message', data.get('data'))


def list_rows(ctx, dt, *fields):
    rows = get(ctx, resource(dt), fields=json.dumps(['name', *fields]), limit_page_length=1000)
    assert len(rows) < 1000
    return rows


def account(role):
    ctx = browser.new_context(base_url=BASE, locale='ru-RU', viewport={'width':1440,'height':960},
                              service_workers='block')
    ctx.set_default_timeout(45000)
    def route(req):
        if urlsplit(req.request.url).netloc == '127.0.0.1:18800':
            req.continue_()
        else:
            OUTBOUND.add(urlsplit(req.request.url).hostname)
            req.abort()
    ctx.route('**/*', route)
    def websocket(ws):
        if urlsplit(ws.url).netloc == '127.0.0.1:18800':
            ws.connect_to_server()
        else:
            OUTBOUND.add(urlsplit(ws.url).hostname)
            ws.close()
    ctx.route_web_socket(re.compile(r'^wss?://(?!127\.0\.0\.1:18800/)'), websocket)
    if role:
        user = CREDENTIALS[role]
        response = ctx.request.post(BASE + API + 'login', form={'usr': user['email'], 'pwd': user['password']})
        assert response.ok, f'HTTP {response.status} login'
        assert get(ctx, API + 'frappe.auth.get_logged_user') == user['email']
    return ctx


def seed_tasks():
    if not args.seed:
        return
    state = json.loads(STATE.read_text()) if STATE.exists() else {'tag':'QA2-'+uuid4().hex[:8]}
    token = re.search('data-csrf="([^"]+)"', sales.request.get(BASE+'/saures').text())[1]
    for key, offset, hour, status in [('today', 0, '00:00:00', 'Todo'), ('late', -1, '23:59:59', 'In Progress'),
                                      ('next', 1, '00:00:00', 'Backlog'), ('done', -1, '17:00:00', 'Done')]:
        if key in state:
            continue
        data = dict(title=state['tag']+' '+key, assigned_to=CREDENTIALS['Sales User']['email'], status=status,
                    priority='Medium', reference_doctype=LEAD, reference_docname=IDS['lead'],
                    due_date=f'{today+timedelta(days=offset)} {hour}')
        r = sales.request.post(BASE+resource(TASK), data=data, headers={'X-Frappe-CSRF-Token':token})
        assert r.ok, f'HTTP {r.status} {key}'
        state[key] = r.json()['data']['name']
        STATE.write_text(json.dumps(state))


def snapshot(ctx):
    leads = list_rows(ctx, LEAD, 'creation', 'converted', 'status', 'lead_owner', KEY)
    deals = list_rows(ctx, DEAL, 'status', 'deal_owner', KEY)
    deals = [get(ctx, resource(DEAL, row['name'])) for row in deals]
    tasks = list_rows(ctx, TASK, 'due_date', 'status', 'assigned_to', 'title')
    stages = {dt:{row['name']:row['type'] for row in list_rows(ctx, dt+' Status','type')} for dt in (LEAD, DEAL)}
    products = {row['name']:row for row in list_rows(ctx, PRODUCT, 'custom_saures_source_offer_id',
                                                     'custom_saures_price_currency','custom_saures_price_snapshot')}
    return leads, deals, tasks, stages, products


def money(rows, products):
    amounts = []
    for deal in rows:
        if deal['currency'] != 'RUB' or not deal.get('products'):
            continue
        lines = deal['products']
        if any(not (line['rate'] > 0 and line['qty'] > 0) for line in lines):
            continue
        refs = [products.get(line['product_code']) for line in lines]
        if any(not row or (row.get('custom_saures_source_offer_id') and
               (not row.get('custom_saures_price_snapshot') or row.get('custom_saures_price_currency') != 'RUB'))
               for row in refs):
            continue
        net = sum(Decimal(str(line['net_amount'])) for line in lines)
        assert net == Decimal(str(deal['net_total']))
        amounts.append(net)
    if not amounts:
        return '—'
    return f'{sum(amounts):,.2f} ₽'.replace(',', '\u00a0').replace('.', ',')


def expected(records, start, end, owner=None, pipe=None):
    leads, deals, tasks, stages, products = records
    def rows(dt, items, field):
        return [row for row in items if (not owner or row[field] == owner)
                and (not pipe or dt != pipe['kind'] or row[KEY] == pipe['name'])]
    leads = rows(LEAD, leads, 'lead_owner')
    deals = rows(DEAL, deals, 'deal_owner')
    tasks = rows(TASK, tasks, 'assigned_to')
    def within(day):
        return bool(day and start.isoformat() <= day[:10] <= end.isoformat())
    new = [lead for lead in leads if within(lead['creation'])]
    active = {'Open','Ongoing','On Hold'}
    open_leads = [lead for lead in leads if not lead['converted'] and stages[LEAD][lead['status']] in active]
    open_deals = [deal for deal in deals if stages[DEAL][deal['status']] in active]
    won, lost = [], []
    for deal in deals:
        kind = stages[DEAL][deal['status']]
        if kind not in ('Won','Lost'):
            continue
        when = deal.get('closed_date')
        if not when:
            history = deal.get('status_change_log', [])
            when = history[-1].get('from_date') if history and history[-1]['from'] == deal['status'] else None
        if within(when):
            (won if kind == 'Won' else lost).append(deal)
    pending = [row for row in tasks if row.get('due_date') and row['status'] in ('Backlog','Todo','In Progress')]
    dates = Counter(row['due_date'][:10] for row in pending)
    ratio = sum(lead['converted'] for lead in new) / len(new) if new else None
    return dict(new_leads=len(new), active_leads=len(open_leads), active_deals=len(open_deals),
                active_amount=money(open_deals,products), won_deals=len(won), won_amount=money(won,products),
                lost_deals=len(lost), conversion='—' if ratio is None else f'{ratio:.1%}'.replace('.',','),
                today_tasks=dates[str(today)], overdue_tasks=sum(v for k,v in dates.items() if k<str(today)))


def report(ctx, start, end, **kw):
    return get(ctx, DASH, from_date=str(start), to_date=str(end), include_users=1, **kw)


def cards(data):
    return {item['name']:item['data']['value'] for item in data['layout'] if item['type']=='number_chart'}


def compare(data, records, start, end, owner=None, pipe=None):
    owner = owner or CREDENTIALS['Sales User']['email']
    actual = cards(data)
    target = expected(records, start, end, owner, pipe)
    assert actual == target, f'Ожидалось {target}, получено {actual}'
    return actual


def browser_login():
    login = guest.new_page()
    login.goto('/login?redirect-to=/crm')
    expect(login.locator('#login_email')).to_be_visible()
    logo = login.locator('img[src*="saures-square"]').first
    expect(logo).to_be_visible()
    assert logo.evaluate('img=>img.naturalWidth>0')
    login_text = login.locator('body').inner_text()
    branded = 'SAURES CRM' in login.title() and 'SAURES CRM' in login_text
    untranslated = re.findall(r'\b(?:Sign In|Welcome|Email|Forgot password|Password)\b', login_text)
    login.fill('#login_email', CREDENTIALS['Sales User']['email'])
    login.fill('#login_password', CREDENTIALS['Sales User']['password'])
    login.locator('#login_password').press('Enter')
    login.wait_for_url(re.compile(r'/crm/dashboard'),timeout=45000)
    expect(text(login,'Новые лиды')).to_be_visible(timeout=45000)
    assert get(guest, API+'frappe.auth.get_logged_user') == CREDENTIALS['Sales User']['email']
    token = login.evaluate('window.csrf_token')
    logout = guest.request.post(BASE+API+'logout', headers={'X-Frappe-CSRF-Token':token})
    assert logout.ok, f'HTTP {logout.status} logout'
    status = guest.request.get(BASE+DASH).status
    assert status in (401,403),f'HTTP {status} after logout'
    assert branded, 'Нет названия SAURES CRM, логотип и вход работают'
    assert not untranslated, 'Нет перевода: '+', '.join(untranslated)
    return 'Логотип, название, русская форма, сеанс и выход'


def guest_check():
    for path in ('/crm', '/crm/dashboard', DASH, CHART+'?name=active_deals&type=number_chart',
                 API+'saures_crm.dashboard.get_dashboard',resource(DEAL)):
        r = guest.request.get(BASE+path,max_redirects=0)
        assert r.status in (401,403), f'HTTP {r.status} {path}'
    return 'Гость лишён доступа к CRM, данным и обоим API'


def permissions():
    for ctx in (viewer,):
        for path in (DASH, CHART+'?name=active_deals&type=number_chart', API+'saures_crm.dashboard.get_dashboard'):
            r = ctx.request.get(BASE+path)
            assert r.status in (401,403,417), f'HTTP {r.status} {path}'
    other_id = CREDENTIALS['Other']['deal']
    assert sales.request.get(BASE+resource(DEAL,other_id)).status == 403
    assert other.request.get(BASE+resource(DEAL,IDS['deal'])).status == 403
    for ctx,role in ((sales,'Sales User'),(other,'Other')):
        for owner in ('Administrator',CREDENTIALS['Other' if role=='Sales User' else 'Sales User']['email']):
            data = report(ctx, month, today, user=owner)
            assert data['selected_user'] == CREDENTIALS[role]['email']
            compare(data, snapshot(ctx), month, today, CREDENTIALS[role]['email'])
    return 'Viewer отклонён, два продавца изолированы, смена user не расширяет выборку'


def text(page, label):
    return page.get_by_text(label, exact=True).first


def go(page, path='/crm'):
    response = page.goto(path, wait_until='domcontentloaded',timeout=45000)
    assert response.ok, f'HTTP {response.status} {path}'
    expect(text(page,'Новые лиды')).to_be_visible(timeout=45000)
    assert urlsplit(page.url).path == '/crm/dashboard'
    return page.title()


def dashboard():
    errors.clear()
    go(page)
    for row in data['layout']:
        title = row['data']['title']
        if row['type']=='number_chart':
            expect(text(page,title)).to_be_visible()
            card = page.locator('.vgl-item').filter(has_text=title).first
            assert str(row['data']['value']).replace('\u00a0',' ') in card.inner_text().replace('\u00a0',' ')
        else:
            expect(text(page,title)).to_be_visible()
    assert not errors
    return f'{len(data["layout"])} блоков, показатели сверены с отображением'


def branding():
    go(page)
    expect(page.locator('img[src*="saures-square"]').first).to_be_visible()
    assert page.locator('img[src*="saures-square"]').first.evaluate('img=>img.naturalWidth>0')
    assert 'SAURES CRM' in page.title()
    assert 'saures-square' in page.locator('link[rel="icon"]').last.get_attribute('href')
    return page.title()


def language():
    go(page)
    for label in ('Главная','Контрагенты','Лиды','Сделки','Задачи','Каталог','Настройки','Создать лид',
                  'Создать сделку','Создать задачу','Активные сделки','Просроченные задачи'):
        expect(text(page,label)).to_be_visible()
    assert not re.search(r'\b(Leads|Deals|Tasks|Dashboard|Settings|Today|This Month|Sales User)\b',page.locator('body').inner_text().replace('QA Sales User',''))
    assert page.evaluate('window.timezone.system') == zone
    system = get(admin,resource('System Settings','System Settings'))
    assert system['language']=='ru' and system['date_format']=='dd.mm.yyyy' and system['time_format']=='HH:mm'
    assert system['number_format']=='# ###,##'
    issues = []
    for label, path, pattern in [
            ('Лиды','/crm/leads',r'\b(?:New|Qualified|Nurture|Junk|Contacted)\b'),
            ('Сделки','/crm/deals',r'\b(?:Qualification|Negotiation|Won|Lost)\b'),
            ('Задачи','/crm/tasks',r'\b(?:Backlog|Done|Todo|In Progress|Medium|High|Low|am|pm|Dec)\b'),
            ('Каталог','/desk/fcrm/crm-product',r'\b(?:name|product_name|Add CRM Product|SAURES Vendor SKU)\b')]:
        print('UI-19 checking',label,flush=True)
        navigation(label,path)
        marker = {'Задачи':json.loads(STATE.read_text())['tag'], 'Лиды':'Полное имя', 'Сделки':'Название сделки', 'Каталог':IDS['product']}[label]
        expect(page.get_by_text(marker,exact=False).first).to_be_visible(timeout=45000)
        if label in ('Лиды','Сделки'):
            expect(page.get_by_text('RUB', exact=False).first).to_be_visible(timeout=45000)
        body = page.locator('body').inner_text().replace('QA Sales User','')
        remaining = sorted(set(re.findall(pattern, body)))
        if remaining:
            issues.append(label+' '+', '.join(remaining))
        if label=='Задачи':
            task = get(sales,resource(TASK,str(json.loads(STATE.read_text())['late'])))
            due = datetime.fromisoformat(task['due_date'])
            assert due.strftime('%d.%m') in body and due.strftime('%H:%M') in body
        if label=='Сделки':
            assert 'RUB 222,21' in body or '222,21 ₽' in body
    if issues:
        record(19,'PARTIAL','Меню и главная на русском. Остались: '+'; '.join(issues))
    return 'Русские меню, действия, списки, статусы и даты, часовой пояс '+zone


def periods():
    go(page)
    preset = 'В этом месяце'
    ranges = [('Сегодня',today), ('На этой неделе',today-timedelta(days=today.weekday())),
              ('В этом месяце',month),('В этом квартале',date(today.year,1+3*((today.month-1)//3),1)),
              ('В этом году',date(today.year,1,1))]
    for label,start in ranges:
        text(page,preset).click()
        with page.expect_response(lambda r: DASH in r.url) as pending:
            text(page,label).click()
        data = pending.value.json()['message']
        compare(data, records, start, today)
        preset = label
    start = today-timedelta(days=2)
    compare(report(sales,start,today),records,start,today)
    for pipe in data['pipelines']:
        r = report(sales,month,today,pipeline=pipe['name'])
        compare(r,records,month,today,pipe=pipe)
    assert sales.request.get(BASE+DASH,params={'from_date':str(today),'to_date':str(start)}).status in (400,417)
    return '5 пресетов в браузере, произвольный интервал, воронки и обратные даты через API'


def empty():
    day = date(2001,1,1)
    d = report(sales,day,day)
    actual = compare(d,records,day,day)
    assert actual['new_leads']==actual['won_deals']==actual['lost_deals']==0
    assert actual['conversion']==actual['won_amount']=='—'
    assert not any(item['name']=='lead_trend' for item in d['layout'])
    return 'Пустой период, без конверсии и выручки, текущие остатки сохранены'


def error():
    go(page)
    page.route('**/api/method/crm.api.dashboard.get_dashboard*',lambda route:route.fulfill(
        status=503, json={'exc_type':'ServiceUnavailable'}),times=1)
    page.reload()
    expect(text(page,'Повторить')).to_be_visible()
    expect(text(page,'Новые лиды')).to_have_count(0)
    text(page,'Повторить').click()
    expect(text(page,'Новые лиды')).to_be_visible(timeout=45000)
    return 'HTTP 503, сообщение и успешная повторная загрузка'


def responsive():
    mobile = sales.new_page()
    mobile.set_viewport_size({'width':390,'height':844})
    widths = []
    for path in ('/crm','/crm/leads','/crm/deals','/crm/tasks','/saures'):
        if path=='/crm':
            go(mobile)
        else:
            mobile.goto(path)
            mobile.locator('body').wait_for()
            mobile.wait_for_timeout(900)
        width = mobile.evaluate('document.documentElement.scrollWidth')
        widths.append(width)
        assert width<=391, f'Ширина {path} {width}'
    mobile.close()
    return f'390×844, фактические ширины {widths}'


def navigation(label, path, expected_text=None):
    go(page)
    page.locator('nav').get_by_text(label, exact=True).first.click()
    page.wait_for_url(re.compile(re.escape(path)+r'(?:[/?#]|$)'))
    if expected_text:
        expect(text(page,expected_text)).to_be_visible()
    return path


def counterparty():
    navigation('Контрагенты','/saures')
    expect(page.locator('#saures-counterparties')).to_be_visible(timeout=45000)
    assert get(sales,resource(CP,IDS['cp']))['name']==IDS['cp']
    page.locator('a[href="/crm"]:visible').first.click()
    page.wait_for_url('**/crm/dashboard', timeout=45000)
    expect(text(page,'Новые лиды')).to_be_visible(timeout=45000)
    return 'Реестр, чтение записи и возврат в CRM'


def catalog():
    navigation('Каталог','/desk/fcrm/crm-product')
    product = get(admin,resource(PRODUCT,IDS['product']))
    expect(page.get_by_text(product['product_name'],exact=True).first).to_be_visible(timeout=45000)
    return 'Список CRM Product и контрольный товар'


def actions():
    go(page)
    text(page,'Создать контрагента').click()
    expect(page.locator('form.sc-form input[name="display_name"]')).to_be_visible()
    for label in ('Создать лид','Создать сделку','Создать задачу'):
        go(page)
        text(page,label).click()
        modal = page.get_by_role('dialog').last
        expect(modal).to_be_visible()
        expect(modal.locator('input:visible, textarea:visible').first).to_be_visible()
        expect(modal.get_by_role('button',name=re.compile('Создать|Сохранить')).first).to_be_visible()
        page.keyboard.press('Escape')
    for label,path,needle in [('Активные сделки','/crm/deals','sales=active'),
                              ('Просроченные задачи','/crm/tasks','sales=late')]:
        go(page)
        with page.expect_response(lambda r:'crm.api.doc.get_data' in r.url) as pending:
            text(page,label).click()
        assert path in page.url and needle in page.url
        payload = pending.value.json()['message']
        assert 'data' in payload
        target = cards(data)['active_deals'] if needle=='sales=active' else cards(data)['overdue_tasks']
        actual_names = {str(row['name']) for row in payload['data']}
        _, deals, tasks, stages, _ = records
        if needle == 'sales=active':
            expected_names = {str(row['name']) for row in deals
                              if row['deal_owner']==CREDENTIALS['Sales User']['email']
                              and stages[DEAL][row['status']] in ('Open','On Hold','Ongoing')}
        else:
            expected_names = {str(row['name']) for row in tasks
                              if row['assigned_to']==CREDENTIALS['Sales User']['email']
                              and row['status'] in ('Backlog','Todo','In Progress')
                              and row.get('due_date') and row['due_date'][:10] < str(today)}
        assert {str(name) for name in data['active_names' if needle=='sales=active' else 'overdue_names']} == expected_names
        assert actual_names == expected_names, f'Ожидалось {label} {len(expected_names)}, получено {len(actual_names)}'
        if needle=='sales=late':
            assert str(json.loads(STATE.read_text())['late']) in actual_names
        assert payload['total_count'] == target, f'Ожидалось {label} {target}, получено {payload["total_count"]}'
    go(page)
    page.get_by_role('button',name='Каталог',exact=True).last.click()
    page.wait_for_url('**/desk/**/crm-product*')
    return 'Четыре формы, каталог и совпадение ID активных сделок и просроченных задач'


def regression():
    lead = get(sales,resource(LEAD,IDS['lead']))
    deal = get(sales,resource(DEAL,IDS['converted']))
    receipt = get(admin,resource('Saures Lead Conversion',IDS['lead']))
    assert lead['converted'] and deal['lead']==lead['name'] and receipt['deal']==deal['name']
    assert lead['custom_saures_counterparty']==deal['custom_saures_counterparty']==IDS['cp']
    assert get(sales,resource(TASK,IDS['task']))['reference_docname']==lead['name']
    return 'Связи контрагент, лид, сделка, квитанция конверсии и задача'


def persistence():
    go(page)
    saved = dict(title=page.title(), language=page.evaluate('document.documentElement.lang'),
                 zone=zone, cards=cards(data), settings=get(admin,resource('FCRM Settings','FCRM Settings')))
    saved['settings'] = {key:saved['settings'][key] for key in ('brand_name','brand_logo','favicon')}
    if args.restart:
        original = json.loads(SNAPSHOT.read_text())
        assert original == saved, f'Ожидалось {original}, получено {saved}'
        for key, name in json.loads(STATE.read_text()).items():
            if key == 'tag':
                continue
            task = get(sales,resource(TASK,name))
            assert task['title'].endswith(' '+key) and task['reference_docname']==IDS['lead']
        return 'Настройки, заголовок, показатели и четыре задачи сохранены после рестарта'
    SNAPSHOT.write_text(json.dumps(saved,ensure_ascii=False))
    record(27,'PENDING','Снимок до перезапуска сохранён')


if __name__ == '__main__':
    expect.set_options(timeout=15000)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome',headless=True)
        print('ENV',browser.version,version('playwright'),subprocess.check_output(['git','rev-parse','HEAD'],cwd=REPO).decode().strip())
        print('PROJ',subprocess.check_output(['docker','ps','--filter','publish=18800','--format','{{.Names}}']).decode().strip(),flush=True)
        guest, admin, sales, viewer, other = [account(role) for role in (None,'Administrator','Sales User','SAURES Viewer','Other')]
        errors = []
        page = sales.new_page()
        page.on('pageerror',lambda e:errors.append(type(e).__name__))
        zone = get(admin,resource('System Settings','System Settings'))['time_zone']
        today = datetime.now(ZoneInfo(zone)).date()
        month = today.replace(day=1)
        seed_tasks()
        records = snapshot(sales)
        data = report(sales,month,today)
        target = expected(records,month,today,CREDENTIALS['Sales User']['email'])
        print('Expected',target,'Actual',cards(data),flush=True)
        check(1,lambda:go(page))
        check(2,dashboard)
        for number,keys in enumerate((('new_leads',),('active_leads',),('active_deals',),('active_amount','won_amount'),
                                      ('won_deals',),('lost_deals',),('conversion',),('today_tasks',),('overdue_tasks',)),3):
            def metric():
                expected_values = {k:target[k] for k in keys}
                received = {k:cards(data)[k] for k in keys}
                assert received == expected_values, f'Ожидалось {expected_values}, получено {received}'
                return str(received)
            check(number,metric)
        check(12,periods)
        check(13,actions)
        check(14,counterparty)
        for number,label,path,dt,key in [(15,'Лиды','/crm/leads',LEAD,'lead'),(16,'Сделки','/crm/deals',DEAL,'deal'),
                                         (17,'Задачи','/crm/tasks',TASK,'task')]:
            def nav():
                navigation(label,path)
                rows = list_rows(sales,dt,'title' if dt==TASK else 'custom_saures_project' if dt==DEAL else 'first_name')
                names = [row.get('title') or row.get('custom_saures_project') or row.get('first_name') for row in rows]
                expect(page.get_by_text('Создать',exact=True).first).to_be_visible()
                names = [name for name in names if name]
                expect(page.get_by_text(re.compile('|'.join(re.escape(name) for name in names))).first).to_be_visible(timeout=45000)
                return path
            check(number,nav)
        check(18,catalog)
        check(19,language)
        check(20,branding)
        check(21,browser_login)
        check(22,empty)
        check(23,error)
        check(24,responsive)
        check(25,guest_check)
        check(26,permissions)
        if args.restart:
            check(27,persistence)
        elif not args.only or 27 in args.only:
            check(27,persistence)
        check(28,regression)
        print('Outbound blocked', sorted(OUTBOUND),flush=True)
        if args.only and RESULT.exists():
            RESULTS = {**json.loads(RESULT.read_text()), **RESULTS}
        RESULT.write_text(json.dumps(RESULTS,ensure_ascii=False,indent=2))
        browser.close()
