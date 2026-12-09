from contextlib import closing
import json, sqlite3, tempfile, unittest, zipfile, sys
from pathlib import Path
import test_api as base_api
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import maintenance
class Infrastructure(unittest.TestCase):
 setUpClass=classmethod(base_api.Tests.setUpClass.__func__)
 tearDownClass=classmethod(base_api.Tests.tearDownClass.__func__)
 session=base_api.Tests.session
 admin=base_api.Tests.admin
 def test_diagnostics_permissions(self):
  status,d=self.admin()('/system/diagnostics'); self.assertEqual(status,200); self.assertEqual(d['version'],(Path(__file__).resolve().parents[1]/'VERSION').read_text().strip()); self.assertFalse(d['production_ready']); self.assertEqual(d['journal_mode'],'wal'); self.assertNotIn('path',d)
  self.assertEqual(self.session('manager','DemoManager!2026')('/system/diagnostics')[0],403); self.assertEqual(self.session()('/system/diagnostics')[0],401)
 def test_backup_restore_and_revoke(self):
  a=self.admin(); status,client=a('/clients','POST',{'name':'Backup test'}); self.assertEqual(status,201)
  src=Path(self.temp.name)/'test.sqlite3'
  with tempfile.TemporaryDirectory() as td:
   root=Path(td); archive=root/'backup.zip'; target=root/'restored.sqlite3'
   m=maintenance.snapshot(src,archive); self.assertEqual(m,maintenance.verify(archive)); self.assertEqual(m['mode'],'demo')
   with self.assertRaises(FileExistsError): maintenance.snapshot(src,archive)
   with self.assertRaises(ValueError): maintenance.restore(archive,target,'local')
   self.assertFalse(target.exists()); maintenance.restore(archive,target,'demo'); self.assertEqual(maintenance.inspect_db(target)['integrity'],'ok')
   with closing(sqlite3.connect(target)) as db:
    self.assertEqual(db.execute('SELECT name FROM clients WHERE id=?',(client['id'],)).fetchone()[0],'Backup test'); self.assertEqual(db.execute('SELECT count(*) FROM sessions').fetchone()[0],0); self.assertEqual(db.execute('SELECT count(*) FROM partner_sessions').fetchone()[0],0)
   with self.assertRaises(FileExistsError): maintenance.restore(archive,target,'demo')
   self.assertEqual(a('/auth/me')[0],200)
 def test_tampered_archive_and_extra_members(self):
  with tempfile.TemporaryDirectory() as td:
   root=Path(td); original=root/'orig.zip'; bad=root/'bad.zip'; extra=root/'extra.zip'; src=Path(self.temp.name)/'test.sqlite3'
   maintenance.snapshot(src,original)
   with zipfile.ZipFile(original) as z: m=json.loads(z.read('manifest.json')); data=z.read('database.sqlite3')
   m['sha256']='0'*64
   with zipfile.ZipFile(bad,'w') as z: z.writestr('manifest.json',json.dumps(m)); z.writestr('database.sqlite3',data)
   with self.assertRaises(ValueError): maintenance.restore(bad,root/'bad.sqlite3','demo')
   self.assertFalse((root/'bad.sqlite3').exists())
   with zipfile.ZipFile(extra,'w') as z: z.writestr('../evil','x'); z.writestr('manifest.json',json.dumps(m)); z.writestr('database.sqlite3',data)
   with self.assertRaises(ValueError): maintenance.verify(extra)
