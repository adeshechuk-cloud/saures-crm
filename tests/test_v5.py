import unittest
from datetime import date,timedelta
from test_api import Tests as Base
class Sales(unittest.TestCase):
 setUpClass=classmethod(Base.setUpClass.__func__)
 tearDownClass=classmethod(Base.tearDownClass.__func__)
 session=Base.session
 admin=Base.admin
 def client(self,a,tag):return a('/clients','POST',{'name':'Sales '+tag})[1]
 def deal(self,a,tag):
  cl=self.client(a,tag);s,d=a('/sales/deals','POST',{'client_id':cl['id'],'title':tag,'next_action':'Позвонить','next_due':'2030-01-01','amount':100000,'probability':30});self.assertEqual(s,201,d);return cl,d
 def test_lead_convert(self):
  a=self.admin();cl=self.client(a,'lead');s,l=a('/sales/leads','POST',{'client_id':cl['id'],'title':'Лид','need':'Подбор R1'});self.assertEqual(s,201);path='/sales/leads/%s/convert'%l['id'];self.assertEqual(a(path,'POST',{})[0],400);d={'next_action':'Отправить КП','next_due':'2030-01-01'};s,r=a(path,'POST',d);self.assertEqual(s,201,r);self.assertEqual(a(path,'POST',d)[1]['id'],r['id']);self.assertEqual(len(a('/sales/deals/'+str(r['id']))[1]['tasks']),1);self.assertEqual(a('/sales/leads/'+str(l['id']))[1]['status'],'Конвертирован')
 def test_deal_next_and_close(self):
  a=self.admin();cl,d=self.deal(a,'next');p='/sales/deals/'+str(d['id']);self.assertEqual(a(p,'PATCH',{'need':'Тест'})[0],200);self.assertEqual(len(a(p)[1]['tasks']),1);self.assertEqual(a(p,'PATCH',{'next_action':'КП'})[0],200);self.assertEqual(len(a(p)[1]['tasks']),2);self.assertEqual(a(p,'PATCH',{'stage':'Проиграна'})[0],400);self.assertEqual(a(p,'PATCH',{'stage':'Проиграна','reason':'Цена'})[0],200);self.assertEqual(a(p,'PATCH',{'stage':'Переговоры'})[0],409)
 def test_quote_order_approval_snapshot(self):
  a=self.admin();cl,d=self.deal(a,'quote');pr=a('/products','POST',{'name':'Товар тест','sku':'Q-TEST','retail':10000,'dealer':8000})[1];p='/sales/deals/'+str(d['id'])+'/quotes';body={'valid_until':(date.today()+timedelta(days=30)).isoformat(),'items':[{'product_id':pr['id'],'quantity':2,'discount_bp':1500}]};s,q=a(p,'POST',body);self.assertEqual(s,201,q);self.assertEqual(q['total'],17000);self.assertEqual(q['status'],'На согласовании');m=self.session('manager','DemoManager!2026');qp='/sales/quotes/'+str(q['id']);self.assertEqual(m(qp+'/approve','POST',{})[0],404);self.assertEqual(a(qp+'/order','POST',{})[0],409);self.assertEqual(a(qp+'/approve','POST',{})[0],200);a('/products/'+str(pr['id']),'PATCH',{'retail':20000});self.assertEqual(a(qp)[1]['total'],17000);s,o=a(qp+'/order','POST',{});self.assertEqual(s,201,o);self.assertEqual(a(qp+'/order','POST',{})[1]['order_id'],o['order_id']);self.assertEqual(a('/orders/'+str(o['order_id']))[1]['total'],17000);self.assertEqual(a(p,'POST',body)[1]['version'],2)
 def test_comment_draft_merge_permissions(self):
  a=self.admin();cl,d=self.deal(a,'draft');p='/sales/deals/'+str(d['id']);self.assertEqual(a(p+'/comment','POST',{'notes':'Уточнить модель'})[0],201);self.assertEqual(a(p+'/drafts','POST',{'channel':'messenger'})[0],201);self.assertEqual(len(a(p)[1]['drafts']),1);v=self.session('viewer','DemoViewer!2026');self.assertEqual(v(p)[0],200);self.assertEqual(v(p+'/drafts','POST',{})[0],403);target=self.client(a,'target');self.assertEqual(a('/clients/merge','POST',{'source_id':cl['id'],'target_id':target['id']})[0],200);self.assertEqual(a(p)[1]['client_id'],target['id']);self.assertEqual(len(a('/clients/'+str(target['id'])+'/360')[1]['interactions']),1)
