import copy,json,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'migration'))
from plan_import import plan,plan_file,PlanError
FIXTURE=ROOT/'migration/fixtures/normalized-demo.json'
class MigrationPlan(unittest.TestCase):
 def data(self):return json.loads(FIXTURE.read_text())
 def test_valid_readonly_rehearsal(self):
  raw=FIXTURE.read_bytes();r=plan_file(FIXTURE);self.assertEqual(r['total_kopecks'],'1790000');self.assertEqual(r['bitrix_awaiting_unf_mapping'],1);self.assertFalse(r['safe_to_import']);self.assertEqual(r['database_writes'],0);self.assertEqual(FIXTURE.read_bytes(),raw)
 def test_duplicates_and_cross_system_identity(self):
  for field,value in [('bitrix_ref','DEMO-B1'),('unf_ref','DEMO-U1'),('ref','DEMO-O1'),('source','crm')]:
   d=self.data();d['orders'][1][field]=value
   with self.subTest(field=field),self.assertRaises(PlanError):plan(d)
 def test_invalid_money_and_links(self):
  for field,value in [('total_kopecks',1),('client_ref','DEMO-NOTFOUND')]:
   d=self.data();d['orders'][0][field]=value
   with self.assertRaises(PlanError):plan(d)
  for field,value in [('product_ref','DEMO-NOTFOUND'),('line_kopecks',1),('quantity',True)]:
   d=self.data();d['orders'][0]['items'][0][field]=value
   with self.assertRaises(PlanError):plan(d)
 def test_production_and_duplicate_json_key_rejected(self):
  d=self.data();d['mode']='production'
  with self.assertRaises(PlanError):plan(d)
  with tempfile.TemporaryDirectory() as t:
   p=Path(t)/'fixture.json';p.write_text('{"mode":"production","mode":"synthetic-demo"}')
   with self.assertRaises(PlanError):plan_file(p)
if __name__=='__main__':unittest.main(verbosity=2)
