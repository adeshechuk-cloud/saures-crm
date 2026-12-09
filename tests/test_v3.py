import unittest
from test_api import Tests as Base
class Commerce(unittest.TestCase):
 setUpClass=classmethod(Base.setUpClass.__func__)
 tearDownClass=classmethod(Base.tearDownClass.__func__)
 session=Base.session
 admin=Base.admin
 def new(self,a,name):return a('/clients','POST',{'name':name})[1]['id']
 def product(self,a):return a('/products','POST',{'sku':'TEST-PRICE','name':'Тест товар','retail':10001,'dealer':8000,'stock':9})[1]
 def test_catalog_order(self):
  a=self.admin();p=self.product(a);cid=self.new(a,'Заказ тест');s,o=a('/orders','POST',{'client_id':cid,'items':[{'product_id':p['id'],'quantity':3,'discount_bp':1250,'unit_price':1}],'delivery_fee':100});self.assertEqual(s,201);self.assertEqual(o['total'],26353);self.assertEqual(o['items'][0]['unit_price'],10001);a('/products/'+str(p['id']),'PATCH',{'retail':12000});self.assertEqual(a('/orders/'+str(o['id']))[1]['total'],26353);self.assertEqual(a('/orders/'+str(o['id']),'PATCH',{'payment':'Оплачен'})[1]['payment'],'Оплачен');self.assertEqual(a('/orders/'+str(o['id']),'PATCH',{'items':[]})[0],400);self.assertEqual(a('/orders?client_id='+str(cid))[1][0]['id'],o['id']);self.assertEqual(a('/products/'+str(p['id']))[1]['stock'],9)
 def test_events(self):
  a=self.admin();cid=self.new(a,'Битрикс тест');p=a('/products')[1][0];d={'event_key':'E1','external_id':'B1','order':{'client_id':cid,'items':[{'product_id':p['id'],'quantity':1,'unit_price':12345}]}};s,x=a('/exchange/bitrix-demo','POST',d);self.assertEqual(s,200);oid=x['order_id'];self.assertTrue(a('/exchange/bitrix-demo','POST',d)[1]['duplicate']);self.assertEqual(a('/exchange/bitrix-demo','POST',dict(d,external_id='B2'))[0],409);s,x=a('/exchange/bitrix-demo','POST',{'event_key':'E2','external_id':'B1','order':{'payment':'Оплачен'}});self.assertEqual(x['order_id'],oid);self.assertEqual(len(a('/orders?client_id='+str(cid))[1]),1);self.assertEqual(a('/orders/'+str(oid))[1]['total'],12345)
 def test_failed_event(self):
  a=self.admin();cid=self.new(a,'Ошибка обмена');d={'event_key':'FAIL','external_id':'FAIL','order':{'client_id':cid,'items':[{'product_id':999999,'quantity':1}]}};self.assertEqual(a('/exchange/bitrix-demo','POST',d)[0],400);self.assertEqual(a('/exchange/bitrix-demo','POST',d)[0],400);ev=next(x for x in a('/exchange/events')[1] if x['event_key']=='FAIL');self.assertEqual(ev['attempts'],2);self.assertEqual(ev['status'],'error');self.assertEqual(a('/orders?client_id='+str(cid))[1],[])
 def test_permissions_and_merge(self):
  a=self.admin();v=self.session('viewer','DemoViewer!2026');m=self.session('manager','DemoManager!2026');self.assertEqual(v('/orders','POST',{})[0],403);self.assertEqual(m('/products','POST',{})[0],403);self.assertEqual(m('/exchange/events')[0],403);src=self.new(a,'Перенос заказов');dst=self.new(a,'Основной заказчик');p=a('/products')[1][0];o=a('/orders','POST',{'client_id':src,'items':[{'product_id':p['id'],'quantity':1}]})[1];self.assertEqual(a('/clients/merge','POST',{'source_id':src,'target_id':dst})[0],200);self.assertEqual(a('/orders/'+str(o['id']))[1]['client_id'],dst)
 def test_invalid_order(self):
  a=self.admin();cid=self.new(a,'Проверка количества');p=a('/products')[1][0];self.assertEqual(a('/orders','POST',{'client_id':cid,'items':[{'product_id':p['id'],'quantity':0}]})[0],400);self.assertEqual(a('/orders','POST',{'client_id':cid,'items':[{'product_id':p['id'],'quantity':1,'discount_bp':10001}]})[0],400);self.assertEqual(a('/orders?client_id='+str(cid))[1],[])
del Base
