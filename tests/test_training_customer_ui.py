"""Chromium smoke tests for the training screen and demo customer intake."""
import os, unittest, re, json, urllib.request, urllib.error, http.cookiejar
import test_final_demo as base

class TrainingCustomerUI(unittest.TestCase):
    setUpClass=classmethod(base.FinalDemo.setUpClass.__func__)
    tearDownClass=classmethod(base.FinalDemo.tearDownClass.__func__)
    login=base.FinalDemo.login
    def test_training_ui(self):
        page=self.login();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
        page.locator('#nav').get_by_role('button',name='Обучение').click();page.get_by_role('button',name='Новое мероприятие',exact=True).click();page.locator('#modal [name=title]').fill('Демо обучение монтажников');page.locator('#modal [name=event_date]').fill('2020-12-18');page.locator('#modal [name=place]').fill('Демо учебный зал');page.locator('#modal [name=capacity]').fill('12');page.locator('#save').click();page.locator('#modal').get_by_role('button',name='Регистрация',exact=True).click();page.get_by_role('button',name='Добавить участника',exact=True).click();page.locator('#modal [name=dealer_id]').select_option('1');page.locator('#modal [name=name]').fill('Демо монтажник');page.locator('#modal [name=position]').fill('Инженер');page.locator('#save').click();page.locator('#modal').get_by_role('button',name='Демо монтажник',exact=True).wait_for();page.locator('#modal').get_by_role('button',name='Завершено',exact=True).click();page.locator('#modal').get_by_text('2020-12-18 · Демо учебный зал · Завершено · 1/12',exact=True).wait_for();page.locator('#modal').get_by_role('button',name='Демо монтажник',exact=True).click();page.locator('#modal [name=status]').select_option('Присутствовал');page.locator('#modal [name=completion]').select_option('1');page.locator('#save').click();page.locator('#modal tr').filter(has_text='Демо монтажник').get_by_text('Подтверждено',exact=True).wait_for()
        if os.environ.get('SAURES_TRAINING_SCREENSHOT'):page.screenshot(path=os.environ['SAURES_TRAINING_SCREENSHOT'],full_page=True)
        self.assertEqual(errors,[]);page.close()
    def test_customer_intake_ui(self):
        page=self.browser.new_page(viewport={'width':1280,'height':900},service_workers='block');errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
        opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        def forward(path,method,headers,body):
            if not path.startswith('/api/v1/customer/'):raise ValueError('Unexpected URL')
            req=urllib.request.Request(self.url+path,data=None if body is None else body.encode(),headers={**headers,'Origin':self.url},method=method)
            try:r=opener.open(req,timeout=10)
            except urllib.error.HTTPError as e:r=e
            with r:return {'status':r.status,'body':r.read().decode()}
        page.expose_function('demoFetch',forward)
        html=re.sub(r'<script[^>]*></script>|<link[^>]*>','',(base.ROOT/'web/client.html').read_text());page.set_content(html);page.add_style_tag(content=(base.ROOT/'web/style.css').read_text());page.evaluate("""() => {window.fetch=async (path,options={})=>{const r=await window.demoFetch(path,options.method||'GET',options.headers||{},options.body??null); return new Response(r.body,{status:r.status,headers:{'Content-Type':'application/json'}})};}""");page.add_script_tag(content=(base.ROOT/'web/client.js').read_text());page.locator('[name=login]').fill('customer1');page.locator('[name=password]').fill('DemoClient!2026');page.get_by_role('button',name='Войти',exact=True).click();page.get_by_role('heading',name='Новое обращение').wait_for();page.locator('[name=title]').fill('Демо обращение клиента UI');page.locator('[name=category]').select_option('Связь');page.locator('[name=description]').fill('Контроллер не на связи');page.get_by_role('button',name='Создать обращение',exact=True).click();page.get_by_text('Демо обращение клиента UI',exact=True).wait_for();self.assertEqual(errors,[]);page.close()

if __name__=='__main__':unittest.main(verbosity=2)
