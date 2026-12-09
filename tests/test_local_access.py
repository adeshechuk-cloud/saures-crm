"""HTTP regression: manager scope, explicit IDs and linked writes."""
import unittest
from datetime import date,timedelta
import test_api as base_api
import test_v6 as partner_tests

class LocalAccess(unittest.TestCase):
    setUpClass=classmethod(base_api.Tests.setUpClass.__func__)
    tearDownClass=classmethod(base_api.Tests.tearDownClass.__func__)
    session=base_api.Tests.session
    admin=base_api.Tests.admin
    def setUp(self):
        self.a=self.admin();self.m=self.session('manager','DemoManager!2026')
        self.foreign=self.create(self.a,'/clients',{'name':'Private '+self._testMethodName})
        self.own=self.create(self.m,'/clients',{'name':'Own '+self._testMethodName})
        self.fid=self.foreign['id'];self.cid=self.own['id']
    def create(self,call,path,body):
        status,data=call(path,'POST',body);self.assertEqual(status,201,(path,status,data));return data
    def blocked(self,path,method='GET',body=None):
        self.assertEqual(self.m(path,method,body)[0],404,(path,method))
    def deal(self,call,cid,**more):
        return self.create(call,'/sales/deals',dict(client_id=cid,title='Scope deal',next_action='Позвонить',next_due='2030-01-01',**more))
    def test_clients_contacts_and_dashboard(self):
        self.assertNotIn(self.fid,[r['id'] for r in self.m('/clients')[1]])
        self.assertEqual(self.m('/clients?q=Private%20'+self._testMethodName+'&page=1')[1]['total'],0)
        self.blocked(f'/clients/{self.fid}');self.blocked(f'/clients/{self.fid}/360')
        self.blocked(f'/clients/{self.fid}','PATCH',{'city':'Запрещено'})
        self.blocked(f'/clients/{self.fid}/contacts','POST',{'name':'Foreign'})
        self.create(self.m,f'/clients/{self.cid}/contacts',{'name':'Own contact'})
        self.assertEqual(len(self.m(f'/clients/{self.cid}/360')[1]['contacts']),1)
        self.assertEqual(self.m('/dashboard')[1]['clients'],len(self.m('/clients')[1]))
        self.assertNotIn(self.fid,[r['id'] for r in self.m('/dashboard')[1]['recent']])
    def test_client_assignment_and_duplicate(self):
        self.assertEqual(self.m(f'/clients/{self.cid}','PATCH',{'owner_id':1})[0],403)
        self.assertEqual(self.m('/clients','POST',{'name':'Reassign attempt','owner_id':1})[0],403)
        self.assertEqual(self.a(f'/clients/{self.fid}','PATCH',{'owner_id':2})[0],200)
        self.assertEqual(self.m(f'/clients/{self.fid}')[0],200)
        self.a(f'/clients/{self.cid}','PATCH',{'email':'access-duplicate@example.invalid'})
        s,r=self.m('/clients','POST',{'name':'Duplicate','email':'access-duplicate@example.invalid'})
        self.assertEqual(s,409);self.assertNotIn('№',r['error'])
    def test_tasks_and_nested_scope(self):
        private=self.create(self.a,'/tasks',{'title':'Private task','owner_id':1,'client_id':self.cid});tid=private['id']
        own=self.create(self.m,'/tasks',{'title':'Own task','client_id':self.cid});oid=own['id']
        self.blocked(f'/tasks/{tid}');self.blocked(f'/tasks/{tid}','PATCH',{'status':'Выполнена'})
        self.assertNotIn(tid,[r['id'] for r in self.m(f'/clients/{self.cid}/360')[1]['tasks']])
        self.assertEqual(self.m(f'/tasks/{oid}','PATCH',{'owner_id':1})[0],403)
        self.assertEqual(self.m(f'/tasks/{oid}','PATCH',{'client_id':self.fid})[0],400)
        self.blocked('/tasks','POST',{'title':'Cross-client','client_id':self.fid})
        self.assertEqual(self.m(f'/tasks/{oid}','PATCH',{'status':'Выполнена'})[0],200)
        self.assertEqual(self.a(f'/tasks/{tid}')[1]['status'],'Открыта')
    def test_dealers_and_orders(self):
        d=self.create(self.a,'/dealers',{'client_id':self.fid,'work':'Secret dealer'})
        self.blocked('/dealers/'+str(d['id']));self.blocked('/dealers/'+str(d['id']),'PATCH',{'work':'Bad'})
        self.blocked('/dealers','POST',{'client_id':self.fid})
        product=self.a('/products')[1][0]['id'];items=[{'product_id':product,'quantity':1}]
        o=self.create(self.a,'/orders',{'client_id':self.fid,'items':items});oid=o['id']
        self.blocked(f'/orders/{oid}');self.blocked(f'/orders/{oid}','PATCH',{'payment':'Оплачен'})
        self.assertEqual(self.m(f'/orders?client_id={self.fid}')[1],[])
        self.blocked('/orders','POST',{'client_id':self.fid,'items':items})
        x=self.create(self.m,'/orders',{'client_id':self.cid,'items':items})
        self.assertEqual(self.m('/orders/'+str(x['id']))[0],200)
        self.assertEqual(self.a(f'/orders/{oid}')[1]['payment'],'Не оплачен')
    def test_sales_and_quote_scope(self):
        d=self.deal(self.a,self.fid);did=d['id'];own=self.deal(self.m,self.cid)
        l=self.create(self.a,'/sales/leads',{'client_id':self.fid,'title':'Private lead'})
        self.blocked(f'/sales/leads/{l["id"]}/qualify','POST',{})
        self.blocked(f'/sales/deals/{did}');self.blocked(f'/sales/deals/{did}','PATCH',{'need':'Bad'})
        self.blocked(f'/sales/deals/{did}/comment','POST',{'notes':'Bad'})
        self.blocked('/sales/leads','POST',{'client_id':self.fid,'title':'Bad'})
        self.assertEqual(self.m(f'/sales/deals?client_id={self.fid}')[1],[])
        self.assertEqual(self.m(f'/sales/deals/{own["id"]}','PATCH',{'owner_id':1})[0],403)
        body={'valid_until':(date.today()+timedelta(days=30)).isoformat(),'items':[{'product_id':self.a('/products')[1][0]['id'],'quantity':1}]}
        q=self.create(self.a,f'/sales/deals/{did}/quotes',body);qid=q['id']
        self.blocked(f'/sales/quotes/{qid}');self.blocked(f'/sales/quotes/{qid}/order','POST',{})
        q=self.create(self.m,f'/sales/deals/{own["id"]}/quotes',body);self.assertEqual(self.m(f'/sales/quotes/{q["id"]}')[0],200)
    def test_service_and_dispatch(self):
        ticket=self.create(self.a,'/service/tickets',{'client_id':self.fid,'title':'Private ticket','description':'Details'})
        tid=ticket['id'];self.blocked(f'/service/tickets/{tid}');self.blocked(f'/service/tickets/{tid}/note','POST',{'note':'Bad'})
        self.blocked('/service/tickets','POST',{'client_id':self.fid,'title':'Bad','description':'Bad'})
        self.assertEqual(self.m(f'/service/tickets?client_id={self.fid}')[1],[])
        self.create(self.m,'/service/tickets',{'client_id':self.cid,'title':'Own ticket','description':'Details'})
        ob=self.create(self.a,'/service/objects',{'client_id':self.fid,'name':'Private object','address':'Demo'})
        self.blocked('/service/objects/'+str(ob['id']))
        body={'client_id':self.fid,'title':'Private request','need':'Demo'}
        req=self.create(self.a,'/dispatch/requests',body);rid=req['id']
        self.blocked(f'/dispatch/requests/{rid}');self.blocked(f'/dispatch/requests/{rid}/cancel','POST',{'note':'Bad'})
        self.blocked('/dispatch/requests','POST',body)
        self.create(self.m,'/dispatch/requests',dict(body,client_id=self.cid,title='Own request'))
        self.assertEqual(self.a(f'/dispatch/requests/{rid}')[1]['status'],'Новая')
    def test_call_link_bypass(self):
        self.a(f'/clients/{self.fid}','PATCH',{'phone':'+79998887766'})
        call=self.create(self.m,'/calls',{'external_id':'scope-foreign-phone','phone':'+79998887766'})
        self.assertEqual(call['matches'],[]);self.assertIsNone(call['client_id']);p='/calls/'+str(call['id'])
        self.assertEqual(self.m(p+'/transcript','POST',{'transcript':'Пришлите КП R1'})[0],200)
        status,analysis=self.m(p+'/analyze','POST',{});self.assertEqual(status,200)
        self.blocked(p+'/approve','POST',{'revision':analysis['revision'],'client_id':self.fid})
        owncall=self.create(self.m,'/calls',{'external_id':'scope-own-client'});p='/calls/'+str(owncall['id'])
        self.assertEqual(self.m(p+'/transcript','POST',{'transcript':'Пришлите КП R1'})[0],200)
        rev=self.m(p+'/analyze','POST',{})[1]['revision']
        other=self.deal(self.a,self.cid)
        self.blocked(p+'/approve','POST',{'revision':rev,'client_id':self.cid,'deal_id':other['id']})
    def test_photo_scope(self):
        r=self.create(self.a,'/dispatch/requests',{'client_id':self.fid,'title':'Photo test','need':'Demo'})
        self.assertEqual(self.a(f'/dispatch/requests/{r["id"]}/assign','POST',{'dealer_id':1})[0],200)
        partner=partner_tests.Partner.partner(self);p=f'/partner/requests/{r["id"]}'
        for status in ('Принята','Связь с клиентом','Монтаж запланирован','В работе'):
            self.assertEqual(partner(p+'/status','POST',{'status':status,'visit':'2030-01-01T10:00:00+03:00'})[0],200)
        self.assertEqual(partner(p+'/report','POST',{'work':'Demo','serials':'DEMO','equipment_cost':0,'labor_cost':0,'result':'Полностью','photos':[{'mime':'image/png','data':partner_tests.PNG}]})[0],200)
        photo=partner(p)[1]['reports'][0]['photos'][0]['id'];self.blocked(f'/dispatch/photos/{photo}')

if __name__=='__main__':unittest.main(verbosity=2)
