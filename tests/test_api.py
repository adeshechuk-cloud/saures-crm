import json, tempfile, subprocess, sys, time, unittest, urllib.request, urllib.error, http.cookiejar, socket
from pathlib import Path
from process_cleanup import stop_test_process
ROOT=Path(__file__).resolve().parents[1]
class Tests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.temp=tempfile.TemporaryDirectory(); s=socket.socket();s.bind(('127.0.0.1',0));cls.port=s.getsockname()[1];s.close();cls.base=f'http://127.0.0.1:{cls.port}/api/v1';cls.proc=subprocess.Popen([sys.executable,str(ROOT/'server.py'),'--demo','--port',str(cls.port),'--db',str(Path(cls.temp.name)/'test.sqlite3')],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
  for _ in range(100):
   try:urllib.request.urlopen(cls.base+'/health',timeout=.5).close();break
   except OSError:time.sleep(.1)
  else:raise RuntimeError('Server failed to start')
 @classmethod
 def tearDownClass(cls):stop_test_process(cls.proc,cls.temp)
 def session(self,login=None,password=None):
  op=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()));csrf=''
  def call(path,method='GET',data=None,token=True):
   nonlocal csrf
   h={'Content-Type':'application/json'}
   if token:h['X-CSRF-Token']=csrf
   req=urllib.request.Request(self.base+path,data=None if data is None else json.dumps(data).encode(),headers=h,method=method)
   try:r=op.open(req);status=r.status;d=json.load(r);r.close()
   except urllib.error.HTTPError as e:status=e.code;d=json.load(e);e.close()
   if path=='/auth/login' and status==200:csrf=d['csrf']
   return status,d
  if login:self.assertEqual(call('/auth/login','POST',{'login':login,'password':password})[0],200)
  return call
 def admin(self):return self.session('admin','DemoAdmin!2026')
 def test_auth(self):
  c=self.session();self.assertEqual(c('/clients')[0],401);self.assertEqual(c('/auth/login','POST',{'login':'admin','password':'wrong'})[0],401);c=self.admin();self.assertEqual(c('/auth/me')[1]['role'],'admin');self.assertEqual(c('/auth/logout','POST')[0],200);self.assertEqual(c('/clients')[0],401)
 def test_demo(self):
  d=self.admin()('/dashboard')[1];self.assertGreaterEqual(d['clients'],80);self.assertGreaterEqual(d['dealers'],20);self.assertGreaterEqual(d['tasks'],29)
 def test_client_and_duplicate(self):
  c=self.admin();status,r=c('/clients','POST',{'name':'Тест клиента','kind':'Организация','email':'unit@example.invalid'});self.assertEqual(status,201);self.assertEqual(c('/clients','POST',{'name':'Дубль','email':'UNIT@example.invalid'})[0],409);self.assertEqual(c('/clients/'+str(r['id']),'PATCH',{'city':'Москва'})[1]['city'],'Москва');self.assertEqual(c('/clients? q=bad'.replace(' ',''))[1],[])
 def test_dealer(self):
  c=self.admin();r=c('/clients','POST',{'name':'Тест дилера'})[1];d=c('/dealers','POST',{'client_id':r['id'],'work':'Монтаж'});self.assertEqual(d[0],201);self.assertEqual(d[1]['name'],r['name']);self.assertEqual(c('/dealers','POST',{'client_id':r['id']})[0],409)
 def test_task(self):
  c=self.admin();s,r=c('/tasks','POST',{'title':'Тест задачи','owner_id':1,'due':'2027-01-01'});self.assertEqual(s,201);self.assertEqual(c('/tasks/'+str(r['id']),'PATCH',{'status':'Выполнена'})[1]['status'],'Выполнена');self.assertEqual(c('/tasks','POST',{'title':'Ошибка','due':'2027-02-31'})[0],400)
 def test_permissions(self):
  c=self.session('viewer','DemoViewer!2026');self.assertEqual(c('/clients')[0],200);self.assertEqual(c('/clients','POST',{'name':'Запрет'})[0],403);self.assertEqual(c('/audit')[0],403);a=self.admin();self.assertEqual(a('/clients','POST',{'name':'Запрет'},False)[0],403)
 def test_audit_and_integrations(self):
  a=self.admin();self.assertTrue(a('/audit')[1]);self.assertTrue(all(x['mode']=='disabled' for x in a('/integrations')[1]))
if __name__=='__main__':unittest.main(verbosity=2)
