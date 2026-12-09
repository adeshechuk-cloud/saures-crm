"""Real server + SQLite; Chromium UI via explicit test-only fetch bridge."""
import contextlib, json, os, socket, sqlite3, subprocess, sys, tempfile, time, unittest, urllib.request, urllib.error
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from run_local_demo import check_db
from desktop_core import instance_lock
from playwright.sync_api import sync_playwright
from browser_runtime import chromium_options
from process_cleanup import stop_test_process

class FinalDemo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory()
        with socket.socket() as s:s.bind(('127.0.0.1',0));cls.port=s.getsockname()[1]
        cls.url=f'http://127.0.0.1:{cls.port}'
        cls.proc=subprocess.Popen([sys.executable,str(ROOT/'run_local_demo.py'),'--no-browser','--port',str(cls.port),'--data-dir',cls.temp.name],cwd=ROOT,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        for _ in range(100):
            if cls.proc.poll() is not None:raise RuntimeError('Demo server exited')
            try:
                with urllib.request.urlopen(cls.url+'/api/v1/health',timeout=.5) as r:json.load(r)
                break
            except OSError:time.sleep(.1)
        else:raise RuntimeError('Demo server not ready')
        cls.pw=sync_playwright().start();cls.browser=cls.pw.chromium.launch(**chromium_options())
    @classmethod
    def tearDownClass(cls):
        cls.browser.close();cls.pw.stop();stop_test_process(cls.proc,cls.temp)
    def login(self,role='admin'):
        page=self.browser.new_page(viewport={'width':1440,'height':1000},service_workers='block')
        # No browser navigation: runner prohibits network URLs. Render actual HTML/JS
        # in about:blank and bridge fetch to a real HTTP server with a cookie jar.
        import base64, http.cookiejar
        opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        def forward(path,method,headers,body):
            if not path.startswith('/api/v1/'):raise ValueError('Unexpected URL')
            req=urllib.request.Request(self.url+path,data=None if body is None else body.encode(),headers={**headers,'Origin':self.url},method=method)
            try:r=opener.open(req,timeout=10)
            except urllib.error.HTTPError as e:r=e
            with r:
                data=r.read();ctype=r.headers['Content-Type']
                if ctype.startswith('application/vnd.openxmlformats'):return {'status':r.status,'body':base64.b64encode(data).decode(),'binary':True,'ctype':ctype}
                return {'status':r.status,'body':data.decode('utf-8'),'ctype':ctype}
        page.expose_function('demoFetch',forward)
        html=(ROOT/'web/index.html').read_text()
        import re
        html=re.sub(r'<script[^>]*></script>|<link[^>]*>','',html)
        html=html.replace('/brand-logo.png','data:image/png;base64,'+base64.b64encode((ROOT/'web/brand-logo.png').read_bytes()).decode())
        page.set_content(html)
        page.add_style_tag(content=(ROOT/'web/style.css').read_text())
        page.evaluate("""() => { const storage=new Map(); Object.defineProperty(window,'localStorage',{value:{getItem:k=>storage.get(k)??null,setItem:(k,v)=>storage.set(k,String(v))}}); window.fetch=async (path,options={})=>{const r=await window.demoFetch(path,options.method||'GET',options.headers||{},options.body??null); return new Response(r.binary?Uint8Array.from(atob(r.body),c=>c.charCodeAt(0)):r.body,{status:r.status,headers:{'Content-Type':r.ctype||'application/json'}})}; }""")
        page.add_script_tag(content=(ROOT/'web/app.js').read_text());page.locator('[name=login]').fill(role);page.locator('[name=password]').fill({'admin':'DemoAdmin!2026','manager':'DemoManager!2026','viewer':'DemoViewer!2026'}[role]);page.get_by_role('button',name='Войти',exact=True).click();page.locator('.dashboard-grid').wait_for(timeout=15000)
        return page
    def test_password_change_ui(self):
        import server
        page=self.login('viewer');errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
        try:
            page.locator('#profile').click();page.get_by_role('heading',name='Безопасность',exact=True).wait_for()
            page.get_by_role('button',name='Сменить пароль',exact=True).click()
            dialog=page.locator('#modal');dialog.locator('[name=password]').fill('DemoViewer!2026');dialog.locator('[name=new_password]').fill('DemoViewer!2026-new');dialog.locator('[name=confirm_password]').fill('DemoViewer!2026-mismatch');page.locator('#save').click();page.get_by_text('Пароли не совпадают',exact=True).wait_for()
            dialog.locator('[name=confirm_password]').fill('DemoViewer!2026-new');page.locator('#save').click();page.locator('#login').wait_for(state='visible')
            page.locator('#login [name=login]').fill('viewer');page.locator('#login [name=password]').fill('DemoViewer!2026-new');page.get_by_role('button',name='Войти',exact=True).click();page.locator('.dashboard-grid').wait_for()
            self.assertEqual(errors,[])
        finally:
            page.close()
            with contextlib.closing(sqlite3.connect(Path(self.temp.name)/'demo.sqlite3')) as c,c:
                c.execute("UPDATE users SET password=? WHERE login='viewer'",(server.password_hash('DemoViewer!2026'),));c.execute("DELETE FROM sessions WHERE user_id=(SELECT id FROM users WHERE login='viewer')")
    def test_dashboard_live(self):
        page=self.login();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
        d=page.evaluate("fetch('/api/v1/local-dashboard').then(r=>r.json())")
        self.assertEqual(d['orders'],24);self.assertEqual(d['deals'],4);self.assertEqual(d['leads'],2)
        self.assertEqual([x.inner_text() for x in page.locator('.kpi-value').all()],list(map(str,[d['leads'],d['deals'],d['orders'],d['open_tasks']])))
        self.assertTrue(page.get_by_text('SAURES Cloud: не подключено.',exact=True).is_visible())
        if os.environ.get('SAURES_SCREENSHOT'):page.screenshot(path=os.environ['SAURES_SCREENSHOT'],full_page=True)
        page.locator('.dashboard-grid').get_by_role('button',name='Заказ №24',exact=True).click();page.locator('#modal').wait_for();self.assertIn('24',page.locator('#modal-title').inner_text());page.locator('#close-modal').click()
        page.locator('#theme').click();self.assertEqual(page.locator('html').get_attribute('data-theme'),'dark')
        page.set_viewport_size({'width':390,'height':844});self.assertTrue(page.locator('#menu').is_visible());page.locator('#menu').click();self.assertTrue(page.locator('aside').is_visible());page.get_by_role('button',name='Клиенты',exact=False).first.click();page.locator('h1',has_text='Клиенты').wait_for();self.assertFalse(page.locator('aside').is_visible());self.assertEqual(errors,[]);page.close()
    def test_client_create_persists(self):
        page=self.login();page.locator('#nav').get_by_role('button',name='Клиенты',exact=False).click();page.get_by_role('button',name='Добавить клиента',exact=True).click();page.locator('#modal [name=name]').fill('Демо проверка итоговой сборки');page.locator('#modal [name=city]').fill('Москва');page.locator('#save').click();page.locator('#modal').wait_for(state='hidden');page.close();page=self.login();page.locator('#nav').get_by_role('button',name='Клиенты',exact=False).click();page.get_by_role('button',name='Демо проверка итоговой сборки',exact=True).wait_for();page.close()
        with contextlib.closing(sqlite3.connect(Path(self.temp.name)/'demo.sqlite3')) as c:self.assertEqual(c.execute("SELECT count(*) FROM clients WHERE name='Демо проверка итоговой сборки'").fetchone()[0],1)
    def test_viewer_manager_scope(self):
        with contextlib.closing(sqlite3.connect(Path(self.temp.name)/'demo.sqlite3')) as c, c:
            c.execute("INSERT INTO tasks(title,owner_id,due,status,created,updated) VALUES('Admin only demo task',1,'2026-01-01','Открыта','2026-01-01','2026-01-01')")
        page=self.login('manager');d=page.evaluate("fetch('/api/v1/local-dashboard').then(r=>r.json())");self.assertEqual(d['scope'],'own');self.assertNotIn('Admin only demo task',[r['title'] for r in d['tasks']]);page.close()
        page=self.login('viewer');d=page.evaluate("fetch('/api/v1/local-dashboard').then(r=>r.json())");self.assertEqual(d['calls'],[]);self.assertEqual(d['tickets'],[]);page.close()
    def test_global_search_opens_record(self):
        page=self.login();page.keyboard.press('Control+k');self.assertEqual(page.locator('#global-search').evaluate('(e)=>e===document.activeElement'),True)
        page.locator('#global-search').fill('#24');page.locator('#global-search').press('Enter')
        page.get_by_role('heading',name='Поиск по CRM').wait_for()
        page.get_by_role('button',name='Заказ №24',exact=True).wait_for()
        if os.environ.get('SAURES_SEARCH_SCREENSHOT'):page.screenshot(path=os.environ['SAURES_SEARCH_SCREENSHOT'],full_page=True)
        page.get_by_role('button',name='Заказ №24',exact=True).click();page.locator('#modal').wait_for();self.assertEqual(page.locator('#modal-title').inner_text(),'Заказ №24');page.locator('#close-modal').click()
        page.locator('#global-search').fill('нетсовпадений999');page.locator('#global-search').press('Enter');page.get_by_text('Совпадений нет',exact=True).wait_for();page.close()
    def test_control_centre(self):
        with contextlib.closing(sqlite3.connect(Path(self.temp.name)/'demo.sqlite3')) as c,c:
            tid=c.execute("INSERT INTO tasks(title,owner_id,due,status,created,updated) VALUES('Проверить срок контрольного поручения',2,'2018-01-01','Открыта','2018','2018')").lastrowid
            did=c.execute("INSERT INTO deals(client_id,owner_id,title,pipeline,stage,need,next_action,next_due,created,updated) VALUES(1,2,'Контрольная сделка UI','B2B','Переговоры','','Связаться с заказчиком','2018-01-01','2018','2018')").lastrowid
        page=self.login('manager');errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
        page.locator('#nav').get_by_role('button',name='Контроль сроков').click();page.get_by_role('heading',name='Контроль сроков',exact=True).wait_for()
        row=page.locator('tr').filter(has_text='Проверить срок контрольного поручения');row.wait_for()
        if os.environ.get('SAURES_CONTROL_SCREENSHOT'):page.screenshot(path=os.environ['SAURES_CONTROL_SCREENSHOT'],full_page=True)
        row.get_by_role('button',name='Выполнено',exact=True).click();row.wait_for(state='detached')
        page.locator('.card').filter(has_text='Контрольные даты сделок').get_by_role('button',name='Открыть').click()
        row=page.locator('tr').filter(has_text='Контрольная сделка UI');row.get_by_role('button',name='Создать задачу',exact=True).click();row.get_by_text('Задача №',exact=False).wait_for()
        page.locator('.card').filter(has_text='Нарушение SLA первой реакции').get_by_role('button',name='Открыть').click();page.get_by_role('heading',name='Нарушение SLA первой реакции').wait_for()
        self.assertEqual(errors,[]);page.close()
        with contextlib.closing(sqlite3.connect(Path(self.temp.name)/'demo.sqlite3')) as c,c:
            self.assertEqual(c.execute('SELECT status FROM tasks WHERE id=?',(tid,)).fetchone()[0],'Выполнена')
            self.assertEqual(c.execute('SELECT count(*) FROM deal_tasks WHERE deal_id=?',(did,)).fetchone()[0],1)
            followup=c.execute('SELECT task_id FROM deal_tasks WHERE deal_id=?',(did,)).fetchone()[0]
            c.execute('DELETE FROM deal_tasks WHERE deal_id=?',(did,))
            c.execute("DELETE FROM audit WHERE entity='tasks' AND entity_id IN (?,?)",(tid,followup))
            c.execute('DELETE FROM tasks WHERE id IN (?,?)',(tid,followup))
            c.execute('DELETE FROM deals WHERE id=?',(did,))
    def test_client_owner_ui(self):
        page=self.login();page.locator('#nav').get_by_role('button',name='Клиенты',exact=False).click()
        page.get_by_role('button',name='Добавить клиента',exact=True).click();page.locator('#modal [name=name]').fill('Демо назначение ответственного');page.locator('#save').click();page.locator('#modal').wait_for(state='hidden')
        page.get_by_role('button',name='Демо назначение ответственного',exact=True).click()
        page.get_by_role('button',name='Назначить ответственного',exact=True).click()
        page.locator('#modal [name=owner_id]').select_option('2');page.locator('#save').click()
        page.get_by_role('button',name='Назначить ответственного',exact=True).wait_for();page.close()
        page=self.login('manager');page.locator('#nav').get_by_role('button',name='Клиенты',exact=False).click()
        page.get_by_role('button',name='Демо назначение ответственного',exact=True).wait_for()
        page.locator('#nav').get_by_role('button',name='Задачи',exact=False).click();page.get_by_role('button',name='Создать задачу',exact=True).click()
        page.locator('#modal [name=owner_id] option').first.wait_for(state='attached');options=page.locator('#modal [name=owner_id] option').evaluate_all('(xs)=>xs.map(x=>x.value)');self.assertEqual(options,['2']);page.close()
        with contextlib.closing(sqlite3.connect(Path(self.temp.name)/'demo.sqlite3')) as c,c:
            self.assertEqual(c.execute("SELECT owner_id FROM clients WHERE name='Демо назначение ответственного'").fetchone()[0],2)
    def test_personal_notifications(self):
        with contextlib.closing(sqlite3.connect(Path(self.temp.name)/'demo.sqlite3')) as c,c:
            tid=c.execute("INSERT INTO tasks(title,owner_id,due,status,created,updated) VALUES('Проверить персональное уведомление',2,'2017-01-01','Открыта','2017','2017')").lastrowid
        page=self.login('manager');errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
        page.locator('#notifications').click();page.get_by_role('heading',name='Мои уведомления',exact=True).wait_for()
        row=page.locator('tr').filter(has_text='Проверить персональное уведомление');row.wait_for()
        row.get_by_role('button',name='Отметить прочитанным').click();row.get_by_text('Прочитано',exact=True).wait_for()
        if os.environ.get('SAURES_NOTICE_SCREENSHOT'):page.screenshot(path=os.environ['SAURES_NOTICE_SCREENSHOT'],full_page=True)
        row.get_by_role('button',name='Проверить персональное уведомление').click();page.locator('#modal').wait_for();page.locator('#close-modal').click()
        self.assertEqual(errors,[]);page.close()
        with contextlib.closing(sqlite3.connect(Path(self.temp.name)/'demo.sqlite3')) as c,c:
            self.assertEqual(c.execute('SELECT status FROM tasks WHERE id=?',(tid,)).fetchone()[0],'Открыта')
            c.execute('DELETE FROM local_notification_reads WHERE kind="task" AND source_id=?',(tid,));c.execute('DELETE FROM tasks WHERE id=?',(tid,))
    def test_quote_revision_ui(self):
        # Seed just one synthetic quote against an existing demo deal; remove test records afterwards.
        with contextlib.closing(sqlite3.connect(Path(self.temp.name)/'demo.sqlite3')) as c,c:
            did=c.execute('SELECT id FROM deals ORDER BY id LIMIT 1').fetchone()[0]
            pid=c.execute('SELECT id FROM products WHERE active=1 ORDER BY id LIMIT 1').fetchone()[0]
            qid=c.execute("INSERT INTO quotes(deal_id,version,client_snapshot,title,tier,total,valid_until,terms,status,owner_id,created,updated) VALUES(?,1,'Демо-клиент','Проверка редакции КП','retail',17000,'2030-01-01','Исходные условия','Готово',1,'2026-01-01','2026-01-01')",(did,)).lastrowid
            c.execute("INSERT INTO quote_items(quote_id,product_id,sku,name,quantity,unit_price,discount_bp,line_total) VALUES(?,?,'DEMO-REV','Контроллер тест',2,10000,1500,17000)",(qid,pid))
        page=self.login();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
        page.evaluate('(id)=>quoteDetail(id)',qid)
        page.get_by_role('button',name='Новая редакция',exact=True).click()
        page.locator('#modal [name=valid_until]').fill('2031-01-01');page.locator('#modal [name=terms]').fill('Новые условия оплаты')
        page.locator('#save').click();page.locator('#modal-title').get_by_text('версия 2',exact=False).wait_for()
        page.get_by_text('Новые условия оплаты',exact=True).wait_for();page.get_by_role('button',name='Согласовать',exact=True).wait_for()
        page.get_by_role('button',name='История версий',exact=True).click()
        page.get_by_role('heading',name='История версий КП',exact=True).wait_for();page.get_by_text('Заменено',exact=True).wait_for()
        if os.environ.get('SAURES_REVISION_SCREENSHOT'):page.screenshot(path=os.environ['SAURES_REVISION_SCREENSHOT'],full_page=True)
        page.get_by_role('button',name='Открыть №'+str(qid),exact=True).click();page.locator('#modal-title').get_by_text('версия 1',exact=False).wait_for()
        self.assertEqual(page.get_by_role('button',name='Создать заказ',exact=True).count(),0);self.assertEqual(errors,[]);page.close()
        with contextlib.closing(sqlite3.connect(Path(self.temp.name)/'demo.sqlite3')) as c,c:
            nid=c.execute('SELECT new_id FROM local_quote_revisions WHERE source_id=?',(qid,)).fetchone()[0]
            self.assertEqual(c.execute('SELECT status,total FROM quotes WHERE id=?',(nid,)).fetchone(),('На согласовании',17000))
            c.execute('DELETE FROM local_quote_revisions WHERE source_id=?',(qid,));c.execute('DELETE FROM quote_items WHERE quote_id IN (?,?)',(qid,nid));c.execute('DELETE FROM quotes WHERE id IN (?,?)',(qid,nid))
            c.execute("DELETE FROM audit WHERE entity='quotes' AND entity_id IN (?,?)",(qid,nid))
    def test_host_origin_and_guard(self):
        for headers in ({'Host':'evil.invalid'},{'Origin':'http://evil.invalid'}):
            req=urllib.request.Request(self.url+'/api/v1/health',headers=headers)
            with self.assertRaises(urllib.error.HTTPError) as e:urllib.request.urlopen(req)
            self.assertEqual(e.exception.code,403)
        req=urllib.request.Request(self.url+'/api/v1/auth/login',data=b'{}',headers={'Content-Type':'application/json'},method='POST')
        with self.assertRaises(urllib.error.HTTPError) as e:urllib.request.urlopen(req)
        self.assertEqual(e.exception.code,403)
        with self.assertRaises(RuntimeError):
            with instance_lock(Path(self.temp.name)):pass
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'existing.sqlite3'
            with contextlib.closing(sqlite3.connect(p)) as c, c:c.execute('CREATE TABLE real_data(x)')
            old=p.read_bytes()
            with self.assertRaises(RuntimeError):check_db(p)
            self.assertEqual(old,p.read_bytes())
if __name__=='__main__':unittest.main(verbosity=2)
