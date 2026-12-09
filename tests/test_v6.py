import unittest,json,urllib.request,urllib.error,http.cookiejar,base64
from test_api import Tests as Base
PNG='iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jR1sAAAAASUVORK5CYII='
class Partner(unittest.TestCase):
 setUpClass=classmethod(Base.setUpClass.__func__)
 tearDownClass=classmethod(Base.tearDownClass.__func__)
 session=Base.session
 admin=Base.admin
 def partner(self,login='partner1',password='DemoPartner!2026'):
  op=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()));csrf=''
  def call(path,method='GET',data=None,token=True):
   nonlocal csrf
   h={'Content-Type':'application/json'}
   if token:h['X-CSRF-Token']=csrf
   req=urllib.request.Request(self.base+path,data=None if data is None else json.dumps(data).encode(),headers=h,method=method)
   try:r=op.open(req);status=r.status;d=json.load(r) if r.headers['Content-Type'].startswith('application/json') else r.read();r.close()
   except urllib.error.HTTPError as e:status=e.code;d=json.load(e);e.close()
   if path=='/partner/me' and status==200:csrf=d['csrf']
   return status,d
  self.assertEqual(call('/partner/login','POST',{'login':login,'password':password})[0],200);self.assertEqual(call('/partner/me')[0],200);return call
 def req(self,a,tag):
  cl=a('/clients','POST',{'name':'Partner '+tag})[1];s,r=a('/dispatch/requests','POST',{'client_id':cl['id'],'title':tag,'need':'Подключить R1','address':'Тест','kind':'Монтаж'});self.assertEqual(s,201,r);self.assertEqual(a('/dispatch/requests/'+str(r['id'])+'/assign','POST',{'dealer_id':1})[0],200);return str(r['id'])
 def test_isolation(self):
  a=self.admin();p=self.partner();q=self.partner('partner2');rid=self.req(a,'isolation');path='/partner/requests/'+rid
  self.assertEqual(p('/clients')[0],401);self.assertEqual(a(path)[0],401);self.assertEqual(q(path)[0],404);self.assertEqual(q(path+'/status','POST',{'status':'Принята'})[0],404);self.assertNotIn('phone',p(path)[1]);self.assertEqual(p(path+'/status','POST',{'status':'Принята'},False)[0],403);self.assertEqual(p(path+'/status','POST',{'status':'Отклонена'})[0],400);self.assertEqual(p(path+'/status','POST',{'status':'Отклонена','note':'Нет времени'})[0],200);self.assertEqual(a('/dispatch/requests/'+rid+'/assign','POST',{'dealer_id':2})[0],200);self.assertEqual(p(path)[0],404);self.assertEqual(q(path)[0],200)
 def test_report_review(self):
  a=self.admin();p=self.partner();q=self.partner('partner2');rid=self.req(a,'cycle');path='/partner/requests/'+rid
  self.assertEqual(p(path+'/status','POST',{'status':'В работе'})[0],409)
  for status in ['Принята','Связь с клиентом','Монтаж запланирован','В работе']:
   self.assertEqual(p(path+'/status','POST',{'status':status,'visit':'2030-01-01T10:00:00+03:00'})[0],200)
  self.assertIn('phone',p(path)[1]);body={'work':'Монтаж выполнен','serials':'DEMO-123','equipment_cost':600000,'labor_cost':500000,'result':'Полностью'};self.assertEqual(p(path+'/report','POST',body)[0],400);body['photos']=[{'mime':'image/png','data':PNG}];self.assertEqual(p(path+'/report','POST',body)[0],200);photo=p(path)[1]['reports'][0]['photos'][0]['id'];self.assertEqual(p('/partner/photos/'+str(photo))[1],base64.b64decode(PNG));self.assertEqual(q('/partner/photos/'+str(photo))[0],404);self.assertEqual(p(path+'/report','POST',body)[0],409);review='/dispatch/requests/'+rid+'/review';self.assertEqual(a(review,'POST',{'decision':'revise'})[0],400);self.assertEqual(a(review,'POST',{'decision':'revise','note':'Уточните номер'})[0],200);self.assertEqual(p(path+'/report','POST',body)[0],200);self.assertEqual(a(review,'POST',{'decision':'approve'})[0],200);self.assertEqual(len(p(path)[1]['reports']),2);self.assertEqual(p(path)[1]['assignment']['status'],'Закрыта');self.assertEqual(p(path+'/report','POST',body)[0],409)
 def test_employee_revoke(self):
  a=self.admin();p=self.partner();rid=self.req(a,'employee');s,e=p('/partner/employees','POST',{'login':'installer6','name':'Монтажник','password':'Installer!2026'});self.assertEqual(s,201,e);i=self.partner('installer6','Installer!2026');path='/partner/requests/'+rid;self.assertEqual(i(path)[0],404);self.assertEqual(p(path+'/installer','POST',{'installer_id':e['id']})[0],200);self.assertEqual(i(path)[0],200);self.assertEqual(i('/partner/employees')[0],403);self.assertEqual(a('/dispatch/accounts/'+str(e['id'])+'/disable','POST',{})[0],200);self.assertEqual(i(path)[0],401)
 def test_viewer_sla(self):
  a=self.admin();v=self.session('viewer','DemoViewer!2026');self.assertEqual(v('/dispatch/accounts')[0],403);self.assertEqual(v('/dispatch/requests','POST',{})[0],403);self.assertEqual(v('/dispatch/summary')[0],200);p=self.partner();self.assertTrue(all(x['accept_due'] for x in p('/partner/requests')[1]));self.assertEqual(p('/partner/summary')[0],200)
