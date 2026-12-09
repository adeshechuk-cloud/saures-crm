from contextlib import closing
import unittest, sqlite3
from datetime import datetime, timezone, timedelta
from pathlib import Path
from test_api import Tests as Base
class Analytics(unittest.TestCase):
 setUpClass=classmethod(Base.setUpClass.__func__)
 tearDownClass=classmethod(Base.tearDownClass.__func__)
 session=Base.session
 admin=Base.admin
 def test_summary_reconciles(self):
  a=self.admin();s,d=a('/analytics/summary?from=2020-01-01&to=2029-12-31');self.assertEqual(s,200,d);self.assertEqual(d['orders']['order_amount'],sum(x['amount'] for x in d['monthly']));self.assertEqual(d['orders']['order_amount'],sum(x['amount'] for x in d['products'])+d['orders']['delivery_amount']);self.assertEqual(sum(x['orders'] for x in d['owners']),d['orders']['orders']);self.assertTrue(all(x['closed']+x['failed']+x['open']==x['assigned'] for x in d['dealers']))
 def test_plan_and_auth(self):
  a=self.admin();month=datetime.now(timezone.utc).strftime('%Y-%m');self.assertEqual(a('/analytics/plan','POST',{'month':month,'target':123456})[0],200);self.assertEqual(a('/analytics/plan','POST',{'month':month,'target':222222})[0],200);s,d=a('/analytics/summary');self.assertEqual(s,200,d);self.assertEqual(d['plans'][0]['target'],222222);self.assertEqual(a('/analytics/plan','POST',{'month':'2026-13','target':1})[0],400);self.assertEqual(a('/analytics/plan','POST',{'month':month,'target':True})[0],400);self.assertEqual(a('/analytics/summary?from=2027-01-01&to=2026-01-01')[0],400);self.assertEqual(a('/analytics/plan','POST',{'month':month,'target':1},False)[0],403);self.assertEqual(self.session('manager','DemoManager!2026')('/analytics/summary')[0],403);self.assertEqual(self.session()('/analytics/segments')[0],401)
 def test_reactivation(self):
  a=self.admin();db=Path(self.temp.name)/'test.sqlite3';old=(datetime.now(timezone.utc)-timedelta(days=200)).isoformat();
  with closing(sqlite3.connect(db)) as c, c:
   cid=c.execute('SELECT o.client_id FROM orders o JOIN dealers d ON d.client_id=o.client_id WHERE o.status!=? LIMIT 1',('Отменён',)).fetchone()[0];c.execute('UPDATE orders SET created=? WHERE client_id=?',(old,cid))
  x=next(x for x in a('/analytics/segments')[1] if x['id']==cid);self.assertEqual(x['recency'],200);s,r=a('/analytics/reactivate','POST',{'client_id':cid});self.assertEqual(s,201,r);self.assertEqual(a('/analytics/reactivate','POST',{'client_id':cid})[1]['task_id'],r['task_id']);self.assertTrue(a('/analytics/reactivate','POST',{'client_id':cid})[1]['existing'])
 def test_assistant_no_fabricated_finance(self):
  a=self.admin();self.assertFalse(a('/analytics/ask','POST',{'question':'Покажи выручку за год'})[1]['supported']);self.assertFalse(a('/analytics/ask','POST',{'question':'Какой курс валют?'})[1]['supported']);s,r=a('/analytics/ask','POST',{'question':'Прогноз сделок'});self.assertEqual(s,200,r);self.assertTrue(r['supported']);self.assertEqual(r['mode'],'rules')
