import sys, tempfile, unittest, sqlite3, hashlib
from pathlib import Path
from contextlib import closing
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/'next'/'migration')]
import server
from export_demo import export,literal,TABLES
class Migration(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.tmp=tempfile.TemporaryDirectory();cls.base=Path(cls.tmp.name);cls.source=cls.base/'demo.sqlite3';server.DB=cls.source;server.init(True)
 @classmethod
 def tearDownClass(cls):cls.tmp.cleanup()
 def test_export_and_reconciliation(self):
  path=self.base/'pilot.sql';result=export(self.source,path);sql=path.read_text();self.assertEqual(result['counts']['clients'],80);self.assertEqual(result['counts']['orders'],24);self.assertEqual(result['counts']['products'],8);self.assertEqual(result['counts']['tasks'],40);self.assertEqual(result['sha256'],hashlib.sha256(path.read_bytes()).hexdigest());self.assertTrue(sql.startswith('BEGIN;'));self.assertTrue(sql.endswith('COMMIT;\n'));self.assertIn('Migration reconciliation failed',sql);self.assertNotIn('password',sql);self.assertNotIn('session',sql);self.assertNotIn('employee_mfa',sql)
  with closing(sqlite3.connect(self.source)) as c:
   for name,count in result['counts'].items(): self.assertEqual(sql.count('INSERT INTO saures_pilot.'+name+' ('),count)
   self.assertEqual(result['totals']['order_total_kopecks'],c.execute('select sum(total) from orders').fetchone()[0]);self.assertEqual(result['totals']['item_total_kopecks'],c.execute('select sum(line_total) from order_items').fetchone()[0])
  with self.assertRaises(FileExistsError):export(self.source,path)
 def test_read_only_and_non_demo(self):
  before=hashlib.sha256(self.source.read_bytes()).hexdigest();export(self.source,self.base/'readonly.sql');self.assertEqual(before,hashlib.sha256(self.source.read_bytes()).hexdigest());other=self.base/'local.sqlite3'
  with closing(sqlite3.connect(other)) as c:
   c.execute('create table meta(key text,value text)');c.execute("insert into meta values ('mode','local')");c.commit()
  with self.assertRaises(ValueError):export(other,self.base/'reject.sql')
  self.assertFalse((self.base/'reject.sql').exists())
 def test_sales_export(self):
  source=self.base/'sales.sqlite3'
  with closing(sqlite3.connect(self.source)) as src, closing(sqlite3.connect(source)) as c:
   src.backup(c)
   c.execute("INSERT INTO quotes(id,deal_id,version,client_snapshot,title,tier,total,valid_until,terms,status,owner_id,created,updated) VALUES(1,1,1,'Демо','КП','retail',9000,'2028-01-01','','Готово',2,'2026-12-08','2026-12-08')")
   c.execute("INSERT INTO quote_items VALUES(1,1,1,'DEMO','Демо',1,10000,1000,9000)")
   c.execute("INSERT INTO sales_drafts VALUES(1,1,'email','Демо','Черновик',2,'2026-12-08','2026-12-08')")
   c.commit()
  result=export(source,self.base/'sales.sql');self.assertEqual(result['counts']['leads'],4);self.assertEqual(result['counts']['deals'],4);self.assertEqual(result['counts']['deal_tasks'],4);self.assertEqual(result['counts']['quotes'],1);self.assertEqual(result['counts']['quote_items'],1);self.assertEqual(result['counts']['sales_drafts'],1);self.assertEqual(result['totals']['quote_total_kopecks'],9000);self.assertEqual(result['totals']['quote_item_total_kopecks'],9000)
 def test_partner_export(self):
  source=self.base/'partner.sqlite3'
  with closing(sqlite3.connect(self.source)) as src, closing(sqlite3.connect(source)) as c:
   src.backup(c)
   c.execute("INSERT INTO partner_reports VALUES(1,1,1,1,'Демо работы','DEMO',100,200,'Полностью','2026-12-08')")
   c.execute("INSERT INTO partner_photos VALUES(1,1,'image/png',?)",(b'\x89PNG\r\n\x1a\nSYNTHETIC_MEDIA_SENTINEL',))
   c.commit()
  out=self.base/'partner.sql';result=export(source,out);sql=out.read_text()
  for table,n in [('dealers',20),('partner_users',2),('partner_requests',3),('partner_assignments',2),('partner_reports',1)]:self.assertEqual(result['counts'][table],n)
  self.assertEqual(result['counts']['partner_photos'],1);self.assertIn(b'SYNTHETIC_MEDIA_SENTINEL'.hex(),sql);self.assertNotIn('pilot_partner_credentials',sql);self.assertNotIn('SYNTHETIC_MEDIA_SENTINEL',sql);self.assertNotIn('password',sql)
 def test_service_export(self):
  source=self.base/'service.sqlite3'
  with closing(sqlite3.connect(self.source)) as src, closing(sqlite3.connect(source)) as c:
   src.backup(c)
   c.execute("UPDATE partner_requests SET client_id=(SELECT client_id FROM service_tickets WHERE id=1) WHERE id=1")
   c.execute("INSERT INTO service_visits VALUES(1,1)")
   c.execute("INSERT INTO service_rma(id,ticket_id,device_id,owner_id,status,warranty,created,updated) VALUES(1,1,1,1,'Новая','Не проверена','2026-12-08','2026-12-08')")
   c.execute("INSERT INTO service_rma_history VALUES(1,1,1,'Новая','','2026-12-08')")
   c.commit()
  out=self.base/'service.sql';result=export(source,out);sql=out.read_text()
  for table,n in [('service_objects',1),('service_devices',1),('service_tickets',1),('service_history',1),('service_visits',1),('service_rma',1),('service_rma_history',1),('service_knowledge',1)]:self.assertEqual(result['counts'][table],n)
  self.assertIn('service_serial_case',sql);self.assertIn('service_one_active_rma',sql);self.assertIn('REFERENCES saures_pilot.calls',sql)
 def test_encoding(self):
  value="Клиент ' \\ ; DROP TABLE clients;\n";encoded=literal(value);self.assertNotIn('DROP TABLE',encoded);self.assertEqual(bytes.fromhex(encoded.split("'")[1]).decode(),value);self.assertEqual(literal(None),'NULL');self.assertEqual(literal(9007199254740993),'9007199254740993');self.assertRaises(ValueError,literal,'a\0b')
 def test_voice_and_plan_export(self):
  source=self.base/'voice.sqlite3'
  with closing(sqlite3.connect(self.source)) as src, closing(sqlite3.connect(source)) as c:
   src.backup(c)
   c.execute("INSERT INTO call_drafts VALUES(1,1,'email','Демо','Черновик','2026-12-08','2026-12-08')")
   c.execute("INSERT INTO analytics_plans VALUES('2026-12',123456,1,'2026-12-08')")
   media=b'ID3SYNTHETIC_MEDIA_SENTINEL'
   c.execute("INSERT INTO call_audio VALUES(1,'audio/mpeg',?,?)",(hashlib.sha256(media).hexdigest(),media))
   c.commit()
  out=self.base/'voice.sql';result=export(source,out);sql=out.read_text()
  for table,n in [('calls',3),('call_drafts',1),('analytics_plans',1)]:self.assertEqual(result['counts'][table],n)
  self.assertEqual(result['counts']['call_audio'],1);self.assertIn(media.hex(),sql);self.assertIn('INSERT INTO saures_pilot.legacy_call_details',sql);self.assertNotIn('SYNTHETIC_MEDIA_SENTINEL',sql)
 def test_audio_checksum_mismatch_leaves_no_export(self):
  source=self.base/'corrupt-audio.sqlite3'
  with closing(sqlite3.connect(self.source)) as src, closing(sqlite3.connect(source)) as c:
   src.backup(c)
   c.execute("INSERT INTO call_audio VALUES(1,'audio/mpeg',?,?)",('0'*64,b'ID3'))
   c.commit()
  out=self.base/'corrupt-audio.sql'
  with self.assertRaisesRegex(ValueError,'audio size or checksum'):export(source,out)
  self.assertFalse(out.exists())
 def test_semantic_cross_client_visit_rejected(self):
  source=self.base/'cross.sqlite3'
  with closing(sqlite3.connect(self.source)) as src, closing(sqlite3.connect(source)) as c:
   src.backup(c)
   rid=c.execute('SELECT id FROM partner_requests WHERE client_id<>(SELECT client_id FROM service_tickets WHERE id=1) LIMIT 1').fetchone()[0]
   c.execute('INSERT INTO service_visits VALUES(1,?)',(rid,));c.commit()
  out=self.base/'cross.sql'
  with self.assertRaisesRegex(ValueError,'visit_client'):export(source,out)
  self.assertFalse(out.exists())
 def test_offsetting_order_errors_rejected(self):
  source=self.base/'totals.sqlite3'
  with closing(sqlite3.connect(self.source)) as src, closing(sqlite3.connect(source)) as c:
   src.backup(c)
   old=c.execute('SELECT sum(total) FROM orders').fetchone()[0]
   c.execute('UPDATE orders SET total=total+1 WHERE id=1');c.execute('UPDATE orders SET total=total-1 WHERE id=2');c.commit()
   self.assertEqual(old,c.execute('SELECT sum(total) FROM orders').fetchone()[0])
  out=self.base/'totals.sql'
  with self.assertRaisesRegex(ValueError,'order_totals'):export(source,out)
  self.assertFalse(out.exists())
if __name__=='__main__':unittest.main(verbosity=2)
