"""Real HTTP tests and demo automation race tests for delivery extensions."""
import unittest, sqlite3, json, urllib.request, urllib.error, http.cookiejar
from datetime import datetime, timezone, timedelta
from io import BytesIO
from contextlib import closing
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import test_api as base
import test_v6 as partner_tests
import local_report_xlsx as xlsx
import local_automation_runner as runner

class DeliveryExtensions(unittest.TestCase):
    setUpClass=classmethod(base.Tests.setUpClass.__func__)
    tearDownClass=classmethod(base.Tests.tearDownClass.__func__)
    session=base.Tests.session;admin=base.Tests.admin;partner=partner_tests.Partner.partner
    def dealer(self,did):
        a=self.admin();dl=next(x for x in a('/dealers')[1] if x['id']==did);self.assertEqual(a('/dealers/'+str(did),'PATCH',{'client_id':dl['client_id'],'status':'Активный'})[0],200);return dl['client_id']
    def event(self,tag,cap=1,days=10):
        a=self.admin();day=(datetime.now(timezone.utc).date()+timedelta(days=days)).isoformat();s,x=a('/local-training','POST',{'title':'Demo '+tag,'event_date':day,'place':'Demo','capacity':cap});self.assertEqual(s,201,x);self.assertEqual(a('/local-training/'+str(x['id']),'POST',{'revision':1,'status':'Регистрация'})[0],200);return x['id']
    def test_partner_price_isolation(self):
        a=self.admin();cid=self.dealer(1);other=self.dealer(2);s,p=a('/products','POST',{'sku':'PORTAL-PRICE','name':'Test Portal Price','retail':10000,'dealer':8000});self.assertEqual(s,201,p);pid=p['id'];self.assertEqual(a('/local-pricing/products/'+str(pid),'POST',{'revision':0,'col1':9000,'col2':7500,'col3':6000})[0],200)
        for client,n in [(cid,1),(other,2)]:self.assertEqual(a('/local-pricing/clients/'+str(client),'POST',{'revision':0,'column_no':n})[0],200)
        self.assertEqual(a(f'/local-pricing/clients/{cid}/overrides/{pid}','POST',{'revision':0,'price':8800})[0],200)
        p=self.partner();q=self.partner('partner2');x=p('/partner/pricing')[1];y=q('/partner/pricing')[1];self.assertEqual(next(r for r in x['items'] if r['sku']=='PORTAL-PRICE'),{'sku':'PORTAL-PRICE','name':'Test Portal Price','price':8800,'source':'individual'});self.assertEqual(next(r for r in y['items'] if r['sku']=='PORTAL-PRICE')['price'],7500)
        self.assertEqual(p('/partner/pricing','POST',{})[0],405);self.assertEqual(p('/local-pricing/clients/'+str(other))[0],401)
    def test_partner_training_capacity_and_replay(self):
        self.dealer(1);self.dealer(2);eid=self.event('capacity');p=self.partner();q=self.partner('partner2');path=f'/partner/training/{eid}/register';d={'name':'Демо участник','position':'Инженер'}
        self.assertEqual(p(path,'POST',d,False)[0],403);self.assertEqual(p(path,'POST',{**d,'dealer_id':2})[0],400)
        with ThreadPoolExecutor(2) as pool:r=list(pool.map(lambda s:s(path,'POST',d),[p,q]))
        self.assertEqual(sorted(x[0] for x in r),[201,409]);winner,loser=(p,q) if r[0][0]==201 else (q,p);self.assertEqual(winner(path,'POST',d)[0],200);self.assertEqual(winner(path,'POST',{**d,'position':'Изменено'})[0],409)
        self.assertEqual(len([x for x in winner('/partner/training')[1]['history'] if x['event_id']==eid]),1);self.assertEqual(len([x for x in loser('/partner/training')[1]['history'] if x['event_id']==eid]),0)
        self.assertEqual(len(self.admin()(f'/local-training/{eid}')[1]['people']),1)
    def test_partner_past_and_installer(self):
        self.dealer(1);eid=self.event('past',days=-2);p=self.partner();self.assertNotIn(eid,[e['id'] for e in p('/partner/training')[1]['events']]);self.assertEqual(p(f'/partner/training/{eid}/register','POST',{'name':'Поздно','position':''})[0],409)
        self.assertEqual(p('/partner/employees','POST',{'login':'deliveryinstaller','name':'Demo installer','password':'Installer!2026'})[0],201);i=self.partner('deliveryinstaller','Installer!2026');self.assertEqual(i('/partner/training')[0],403);self.assertEqual(i('/partner/pricing')[0],403)
    def raw(self,role,path):
        op=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()));pw={'admin':'DemoAdmin!2026','manager':'DemoManager!2026','viewer':'DemoViewer!2026'}[role]
        req=urllib.request.Request(self.base+'/auth/login',data=json.dumps({'login':role,'password':pw}).encode(),headers={'Content-Type':'application/json'},method='POST');op.open(req).close()
        try:r=op.open(self.base+path)
        except urllib.error.HTTPError as e:r=e
        with r:return r.status,r.headers['Content-Type'],r.read()
    def test_excel_real_http_scope(self):
        from openpyxl import load_workbook
        a=self.admin();day=datetime.now(timezone.utc).date().isoformat();params='?from='+day+'&to='+day
        for role in ['admin','manager']:
            s,ct,b=self.raw(role,'/local-report.xlsx'+params);self.assertEqual((s,ct),(200,xlsx.MIME));w=load_workbook(BytesIO(b));self.assertEqual(w.sheetnames,['Период','Заказы','Сделки','Проекты']);d=(a if role=='admin' else self.session('manager','DemoManager!2026'))('/local-report'+params)[1];self.assertEqual(w['Период']['B4'].value,'Все сотрудники' if role=='admin' else 'Мои записи');self.assertEqual(len(list(w['Заказы'].values))-1,len(d['orders']));self.assertEqual(round(sum(r[2] for r in list(w['Заказы'].values)[1:])*100),sum(x['amount'] for x in d['orders']));w.close()
        self.assertEqual(self.raw('viewer','/local-report.xlsx'+params)[0],403);self.assertEqual(self.raw('manager','/local-report.xlsx?from=bad')[0],400)
    def test_excel_formula_and_precision(self):
        from openpyxl import load_workbook
        d=dict(period={'from':'2026-01-01','to':'2026-01-01'},scope='own',basis='Demo',orders=[dict(source='=1+1',count=1,amount=123456,delivery=1)],deals=[],projects=[]);w=load_workbook(BytesIO(xlsx.build(d)));self.assertEqual(w['Заказы']['A2'].data_type,'s');self.assertEqual(w['Заказы']['A2'].value,'=1+1');self.assertEqual(w['Заказы']['C2'].value,1234.56);self.assertEqual(w['Заказы']['D2'].value,0.01);w.close();d['orders'][0]['amount']=10**15;self.assertRaises(ValueError,xlsx.build,d)
    def test_automation_preview_and_concurrency(self):
        path=Path(self.temp.name)/'test.sqlite3';a=self.admin();cid=a('/clients','POST',{'name':'Automation test','owner_id':2})[1]['id'];a(f'/clients/{cid}','PATCH',{'owner_id':2})
        with closing(sqlite3.connect(path)) as c,c:did=c.execute("INSERT INTO deals(client_id,owner_id,title,pipeline,stage,need,next_action,next_due,created,updated) VALUES(?,2,'Demo auto','B2B','Переговоры','','Связаться','2010-01-01','2010-01-01','2010-01-01')",(cid,)).lastrowid
        self.assertIn(did,[x['deal_id'] for x in runner.run(path)['items']]);self.assertEqual(runner.run(path)['created'],0)
        with ThreadPoolExecutor(2) as pool:rs=list(pool.map(lambda _:runner.run(path,True),range(2)))
        self.assertEqual(sum(x['deal_id']==did for r in rs for x in r['items']),1)
        with closing(sqlite3.connect(path)) as c:self.assertEqual(c.execute('SELECT count(*) FROM deal_tasks WHERE deal_id=?',(did,)).fetchone()[0],1)
        self.assertNotIn(did,[x['deal_id'] for x in runner.run(path)['items']]);self.assertRaises(ValueError,runner.run,path,False,101)

if __name__=='__main__':unittest.main(verbosity=2)
