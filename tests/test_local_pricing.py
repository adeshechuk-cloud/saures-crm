"""HTTP regression for dealer price columns, individual prices and immutable quotes."""
import unittest
from datetime import date,timedelta
from concurrent.futures import ThreadPoolExecutor
from test_api import Tests as Base

class Pricing(unittest.TestCase):
    setUpClass=classmethod(Base.setUpClass.__func__)
    tearDownClass=classmethod(Base.tearDownClass.__func__)
    session=Base.session;admin=Base.admin
    def setup(self,tag,owner=2,active=True):
        a=self.admin();cl=a('/clients','POST',{'name':'Демо pricing '+tag,'owner_id':owner})[1];cid=cl['id']
        self.assertEqual(a(f'/clients/{cid}','PATCH',{'owner_id':owner})[0],200)
        status,dl=a('/dealers','POST',{'client_id':cid,'status':'Активный' if active else 'Неактивный'});self.assertEqual(status,201,dl)
        status,pr=a('/products','POST',{'sku':'PRICING-'+tag,'name':'Demo '+tag,'retail':10000,'dealer':8000});self.assertEqual(status,201,pr)
        status,d=a('/sales/deals','POST',{'client_id':cid,'owner_id':owner,'title':'Демо сделка','next_action':'КП','next_due':'2030-01-01'});self.assertEqual(status,201,d)
        return cid,pr['id'],d['id'],dl['id']
    def cp(self,pid):return f'/local-pricing/products/{pid}'
    def tp(self,cid):return f'/local-pricing/clients/{cid}'
    def op(self,cid,pid):return self.tp(cid)+f'/overrides/{pid}'
    def configure(self,cid,pid):
        a=self.admin();self.assertEqual(a(self.cp(pid),'POST',{'revision':0,'col1':9000,'col2':7500,'col3':6000})[0],200);self.assertEqual(a(self.tp(cid),'POST',{'revision':0,'column_no':2})[0],200)
    def quote(self,session,did,pid,expected=7500,discount=0):
        return session(f'/sales/deals/{did}/quotes','POST',{'tier':'contract','valid_until':(date.today()+timedelta(days=30)).isoformat(),'items':[{'product_id':pid,'quantity':2,'discount_bp':discount,'expected_unit_price':expected}]})
    def test_column_and_snapshot(self):
        cid,pid,did,_=self.setup('snapshot');self.configure(cid,pid);m=self.session('manager','DemoManager!2026');a=self.admin();s,q=self.quote(m,did,pid);self.assertEqual(s,201,q);self.assertEqual(q['total'],15000);self.assertEqual(q['tier'],'contract')
        self.assertEqual(a(self.cp(pid),'POST',{'revision':1,'col1':9000,'col2':7000,'col3':6000})[0],200)
        self.assertEqual(self.quote(m,did,pid)[0],409);self.assertEqual(m(f'/sales/quotes/{q["id"]}')[1]['total'],15000)
        s,o=m(f'/sales/quotes/{q["id"]}/order','POST',{});self.assertEqual(s,201,o);self.assertEqual(m(f'/orders/{o["order_id"]}')[1]['total'],15000)
    def test_override_and_clear(self):
        cid,pid,did,_=self.setup('override');self.configure(cid,pid);a=self.admin();m=self.session('manager','DemoManager!2026');self.assertEqual(a(self.op(cid,pid),'POST',{'revision':0,'price':6500})[0],200)
        x=next(x for x in m(self.tp(cid))[1]['prices'] if x['product_id']==pid);self.assertEqual((x['source'],x['price']),('individual',6500))
        s,q=self.quote(m,did,pid,6500);self.assertEqual(s,201,q);self.assertEqual(q['total'],13000)
        self.assertEqual(a(self.op(cid,pid),'POST',{'revision':1,'price':None})[0],200);self.assertEqual(self.quote(m,did,pid,6500)[0],409)
        self.assertEqual(self.quote(m,did,pid)[0],201)
    def test_no_stacking_and_stale_price(self):
        cid,pid,did,_=self.setup('stale');self.configure(cid,pid);m=self.session('manager','DemoManager!2026');self.assertEqual(self.quote(m,did,pid,7500,1)[0],400);self.assertEqual(self.quote(m,did,pid,7499)[0],409);self.assertEqual(self.quote(m,did,pid,None)[0],409)
    def test_scope_and_write_policy(self):
        cid,pid,did,_=self.setup('foreign',owner=1);self.configure(cid,pid);m=self.session('manager','DemoManager!2026');v=self.session('viewer','DemoViewer!2026');a=self.admin();self.assertEqual(m(self.tp(cid))[0],404);self.assertEqual(v(self.tp(cid))[0],403);self.assertEqual(m(self.cp(pid))[0],403);self.assertEqual(m(self.tp(cid),'POST',{'revision':1,'column_no':3})[0],403);self.assertEqual(a(self.tp(cid),'POST',{'revision':1,'column_no':3},False)[0],403);self.assertEqual(self.quote(m,did,pid)[0],404)
    def test_inactive_and_unconfigured(self):
        cid,pid,did,dl=self.setup('inactive');a=self.admin();self.assertEqual(self.quote(a,did,pid)[0],409);self.configure(cid,pid);self.assertEqual(a(f'/dealers/{dl}','PATCH',{'client_id':cid,'status':'Неактивный'})[0],200);self.assertFalse(a(self.tp(cid))[1]['active_dealer']);self.assertEqual(self.quote(a,did,pid)[0],409)
    def test_validation_and_concurrent_revision(self):
        cid,pid,did,_=self.setup('validation');a=self.admin();self.assertEqual(a(self.cp(pid),'POST',{'revision':0,'col1':10001,'col2':None,'col3':None})[0],400);self.assertEqual(a(self.cp(pid),'POST',{'revision':0,'col1':True,'col2':None,'col3':None})[0],400)
        b=self.admin();payload={'revision':0,'col1':9000,'col2':7500,'col3':6000};path=self.cp(pid)
        with ThreadPoolExecutor(2) as pool:r=list(pool.map(lambda s:s(path,'POST',payload),[a,b]))
        self.assertEqual(sorted(x[0] for x in r),[200,409]);self.assertEqual(a(self.tp(cid),'POST',{'revision':0,'column_no':True})[0],400)
    def test_catalog_reprice_invalidates_new_quotes(self):
        cid,pid,did,_=self.setup('catalog');self.configure(cid,pid);a=self.admin();s,q=self.quote(a,did,pid);self.assertEqual(s,201,q)
        self.assertEqual(a(f'/products/{pid}','PATCH',{'retail':7000,'dealer':6000})[0],200)
        self.assertEqual(a(self.tp(cid))[1]['prices'],[]);self.assertEqual(self.quote(a,did,pid)[0],409);self.assertEqual(a(f'/sales/quotes/{q["id"]}')[1]['total'],15000)

if __name__=='__main__':unittest.main(verbosity=2)
