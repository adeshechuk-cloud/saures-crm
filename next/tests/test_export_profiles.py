import sys,tempfile,unittest,sqlite3,hashlib
from pathlib import Path
from contextlib import closing
ROOT=Path(__file__).resolve().parents[2];sys.path[:0]=[str(ROOT),str(ROOT/'next/migration')]
import server
from export_profiles import export, valid_inn

class Profiles(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.base=Path(self.tmp.name);self.db=self.base/'demo.sqlite3';old=server.DB
        try:server.DB=self.db;server.init(True)
        finally:server.DB=old
    def update(self,sql,args=()):
        with closing(sqlite3.connect(self.db)) as c,c:c.execute(sql,args)
    def contact(self,phone='+7 900 000-00-00',name='Демо контакт'):
        self.update('INSERT INTO contacts VALUES(5,1,?,?,?,?,?,?,?)',(name,'Инженер',phone,'demo@example.invalid','note','2026-01-01T10:00:00+00:00','2026-01-02T10:00:00+00:00'))
    def test_roundtrip_sql_generation(self):
        self.contact();self.update("UPDATE clients SET inn='7707083893',kpp='770701001',address='DEMO address' WHERE id=1")
        before=hashlib.sha256(self.db.read_bytes()).hexdigest();out=self.base/'p.sql';report=export(self.db,out);sql=out.read_text()
        self.assertEqual(report['contacts'],1);self.assertEqual(report['requisites'],1);self.assertEqual(report['source_addresses_not_mapped'],1);self.assertEqual(report['sha256'],hashlib.sha256(out.read_bytes()).hexdigest());self.assertEqual(before,hashlib.sha256(self.db.read_bytes()).hexdigest());self.assertIn('Client snapshot mismatch',sql);self.assertIn('Profile reconciliation failed',sql);self.assertIn('setval',sql);self.assertNotIn('password',sql);self.assertNotIn('DEMO address'.encode().hex(),sql);self.assertFalse(report['production_migration_allowed'])
        with self.assertRaises(FileExistsError):export(self.db,out)
    def test_bad_contact_fails_closed(self):
        self.contact(phone='bad');out=self.base/'p.sql'
        with self.assertRaises(ValueError):export(self.db,out)
        self.assertFalse(out.exists())
    def test_bad_inn_fails_closed(self):
        self.update("UPDATE clients SET inn='7707083894' WHERE id=1")
        with self.assertRaises(ValueError):export(self.db,self.base/'p.sql')
    def test_empty_and_individual(self):
        self.update("UPDATE clients SET inn='123' WHERE kind='Физлицо' AND id=(SELECT min(id) FROM clients WHERE kind='Физлицо')")
        result=export(self.db,self.base/'p.sql');self.assertEqual(result['contacts'],0);self.assertEqual(result['requisites'],0);self.assertEqual(result['individual_identifiers_not_mapped'],1)
    def test_non_demo_refused(self):
        self.update("UPDATE meta SET value='local' WHERE key='mode'")
        with self.assertRaises(ValueError):export(self.db,self.base/'p.sql')
    def test_checksum(self):
        self.assertTrue(valid_inn('7707083893','Организация'));self.assertFalse(valid_inn('7707083894','Организация'));self.assertFalse(valid_inn('7707083893','ИП'))
if __name__=='__main__':unittest.main(verbosity=2)
