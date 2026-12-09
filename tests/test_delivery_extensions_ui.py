"""Chromium with a test-only HTTP bridge to actual local server."""
import os, unittest, urllib.request, urllib.error, http.cookiejar, re, base64
from io import BytesIO
from datetime import datetime, timezone, timedelta
import test_final_demo as base

class DeliveryExtensionsUI(unittest.TestCase):
    setUpClass=classmethod(base.FinalDemo.setUpClass.__func__)
    tearDownClass=classmethod(base.FinalDemo.tearDownClass.__func__)
    login=base.FinalDemo.login
    def test_xlsx_download(self):
        from openpyxl import load_workbook
        page=self.login();errors=[];page.on('pageerror',lambda e:errors.append(str(e)));page.locator('#nav').get_by_role('button',name='Отчёт по продажам').click()
        with page.expect_download(timeout=15000) as info:page.get_by_role('button',name='Скачать Excel',exact=True).click()
        download=info.value;self.assertTrue(download.suggested_filename.endswith('.xlsx'));w=load_workbook(BytesIO(download.path().read_bytes()));self.assertEqual(w.sheetnames,['Период','Заказы','Сделки','Проекты']);w.close();self.assertEqual(errors,[]);page.close()
    def test_partner_workspace(self):
        admin=self.login()
        day=(datetime.now(timezone.utc).date()+timedelta(days=10)).isoformat()
        admin.evaluate('''async(day)=>{const dl=(await api('/dealers')).find(x=>x.id===1);await api('/dealers/1','PATCH',{client_id:dl.client_id,status:'Активный'});const pr=await api('/products','POST',{sku:'DEMO-PORTAL-UI',name:'Демо оборудование портала',retail:10000,dealer:8000});await api('/local-pricing/products/'+pr.id,'POST',{revision:0,col1:9000,col2:7500,col3:6000});await api('/local-pricing/clients/'+dl.client_id,'POST',{revision:0,column_no:2});const event=await api('/local-training','POST',{title:'Демо семинар для партнёров',event_date:day,place:'Демо зал',capacity:8});await api('/local-training/'+event.id,'POST',{revision:1,status:'Регистрация'})}''',day);admin.close()
        page=self.browser.new_page(viewport={'width':1280,'height':900},service_workers='block');errors=[];page.on('pageerror',lambda e:errors.append(str(e)));opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        def forward(path,method,headers,body):
            if not path.startswith('/api/v1/partner/'):raise ValueError('Unexpected URL')
            req=urllib.request.Request(self.url+path,data=None if body is None else body.encode(),headers={**headers,'Origin':self.url},method=method)
            try:r=opener.open(req,timeout=10)
            except urllib.error.HTTPError as e:r=e
            with r:return {'status':r.status,'body':r.read().decode()}
        page.expose_function('demoFetch',forward)
        html=re.sub(r'<script[^>]*></script>|<link[^>]*>','',(base.ROOT/'web/partner.html').read_text()).replace('/brand-logo.png','data:image/png;base64,'+base64.b64encode((base.ROOT/'web/brand-logo.png').read_bytes()).decode());page.set_content(html);page.add_style_tag(content=(base.ROOT/'web/style.css').read_text());page.evaluate("""() => {window.fetch=async (path,options={})=>{const r=await window.demoFetch(path,options.method||'GET',options.headers||{},options.body??null); return new Response(r.body,{status:r.status,headers:{'Content-Type':'application/json'}})};}""");page.add_script_tag(content=(base.ROOT/'web/partner.js').read_text());page.locator('[name=login]').fill('partner1');page.locator('[name=password]').fill('DemoPartner!2026');page.get_by_role('button',name='Войти',exact=True).click();page.get_by_role('button',name='Договорные цены').click();page.get_by_text('Демо оборудование портала',exact=True).wait_for();page.locator('#close').click();page.get_by_role('button',name='Обучение',exact=True).click();page.locator('tr').filter(has_text='Демо семинар для партнёров').get_by_role('button',name='Записать участника').click();page.locator('#fields [name=name]').fill('Демо участник партнёра');page.locator('#fields [name=position]').fill('Инженер');page.locator('#save').click();page.get_by_text('Демо участник партнёра',exact=True).wait_for();
        if os.environ.get('SAURES_PARTNER_SCREENSHOT'):page.screenshot(path=os.environ['SAURES_PARTNER_SCREENSHOT'],full_page=True)
        self.assertEqual(errors,[]);page.close()
if __name__=='__main__':unittest.main(verbosity=2)
