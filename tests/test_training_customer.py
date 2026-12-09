"""Demo training registry and authenticated customer intake."""
import unittest, secrets
from concurrent.futures import ThreadPoolExecutor
from test_api import Tests as Base

class TrainingCustomer(unittest.TestCase):
    setUpClass=classmethod(Base.setUpClass.__func__)
    tearDownClass=classmethod(Base.tearDownClass.__func__)
    session=Base.session;admin=Base.admin
    def new_event(self,tag,cap=1):
        a=self.admin();s,x=a('/local-training','POST',{'title':'Демо '+tag,'event_date':'2020-12-18','place':'Демо зал','capacity':cap});self.assertEqual(s,201,x);path='/local-training/'+str(x['id']);return a,path,x
    def test_training_lifecycle(self):
        a,path,x=self.new_event('lifecycle');m=self.session('manager','DemoManager!2026');self.assertEqual(m(path)[0],403)
        d={'dealer_id':1,'name':'Демо Участник','position':'Инженер'};self.assertEqual(a(path+'/people','POST',d)[0],409)
        s,x=a(path,'POST',{'revision':1,'status':'Регистрация'});self.assertEqual(s,200,x)
        s,x=a(path+'/people','POST',d);self.assertEqual(s,201,x);pid=x['people'][0]['id'];pp=path+'/people/'+str(pid)
        self.assertEqual(a(path+'/people','POST',{**d,'name':'демо   участник'})[0],409);self.assertEqual(a(path+'/people','POST',{**d,'name':'Другой'})[0],409)
        self.assertEqual(a(pp,'POST',{'revision':1,'status':'Присутствовал','completion':True})[0],409)
        self.assertEqual(a(path,'POST',{'revision':1,'status':'Завершено'})[0],409)
        self.assertEqual(a(path,'POST',{'revision':2,'status':'Завершено'})[0],200)
        s,x=a(pp,'POST',{'revision':1,'status':'Присутствовал','completion':True});self.assertEqual(s,200,x);self.assertEqual(x['people'][0]['completion'],1)
        self.assertEqual(a(pp,'POST',{'revision':1,'status':'Не явился','completion':False})[0],409);self.assertEqual(a(path+'/people','POST',{**d,'name':'Поздний'})[0],409)
    def test_training_capacity_concurrent(self):
        a,path,x=self.new_event('capacity');a(path,'POST',{'revision':1,'status':'Регистрация'});b=self.admin();requests=[(a,'Первый'),(b,'Второй')]
        with ThreadPoolExecutor(2) as pool:r=list(pool.map(lambda pair:pair[0](path+'/people','POST',{'dealer_id':1,'name':pair[1],'position':''}),requests))
        self.assertEqual(sorted(x[0] for x in r),[201,409]);self.assertEqual(len(a(path)[1]['people']),1)
    def portal(self,n):
        import urllib.request,urllib.error,http.cookiejar,json
        op=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()));csrf=''
        def call(path,method='GET',data=None,token=True):
            nonlocal csrf
            req=urllib.request.Request(self.base+'/customer/'+path,data=None if data is None else json.dumps(data).encode(),headers={'Content-Type':'application/json','X-CSRF-Token':csrf if token else ''},method=method)
            try:r=op.open(req,timeout=10)
            except urllib.error.HTTPError as e:r=e
            with r:s=r.status;d=json.load(r)
            if s==200 and path=='me':csrf=d['csrf']
            return s,d
        self.assertEqual(call('login','POST',{'login':'customer'+str(n),'password':'DemoClient!2026'})[0],200);self.assertEqual(call('me')[0],200);return call
    def test_customer_intake_and_scope(self):
        c=self.portal(1);other=self.portal(2);d={'request_key':secrets.token_hex(16),'title':'Demo support','description':'Нет показаний','category':'Показания'};self.assertEqual(c('tickets/create','POST',d,False)[0],403);self.assertEqual(c('tickets/create','POST',{**d,'client_id':2})[0],400)
        s,r=c('tickets/create','POST',d);self.assertEqual(s,201,r);tid=r['id'];self.assertEqual(c('tickets/create','POST',d),(200,{'id':tid,'result':'existing'}));self.assertEqual(c('tickets/create','POST',{**d,'description':'Changed'})[0],409)
        self.assertIn(tid,[x['id'] for x in c('tickets')[1]]);self.assertNotIn(tid,[x['id'] for x in other('tickets')[1]]);a=self.admin();x=a('/service/tickets/'+str(tid))[1];self.assertEqual(x['priority'],'P3');self.assertEqual(x['owner_id'],2);self.assertEqual(x['description'],'Нет показаний')
    def test_customer_rate_and_replay(self):
        c=self.portal(2);d={'title':'Demo rate','description':'Demo','category':'Другое'};keys=[secrets.token_hex(16) for _ in range(11)]
        for k in keys[:10]:self.assertEqual(c('tickets/create','POST',{**d,'request_key':k})[0],201)
        self.assertEqual(c('tickets/create','POST',{**d,'request_key':keys[10]})[0],429);self.assertEqual(c('tickets/create','POST',{**d,'request_key':keys[0]})[0],200)

if __name__=='__main__':unittest.main(verbosity=2)
