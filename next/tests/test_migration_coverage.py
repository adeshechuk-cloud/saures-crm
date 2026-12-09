import json, tempfile, unittest, sys, hashlib, sqlite3
from pathlib import Path
from contextlib import closing
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'next/migration'))
import server
from migration_coverage import inspect
from export_demo import source_columns

class Coverage(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.source=Path(self.temp.name)/'synthetic.sqlite3';old=server.DB
        try:server.DB=self.source;server.init(True)
        finally:server.DB=old
    def test_inventory_omissions_and_no_sensitive_row_values(self):
        before=hashlib.sha256(self.source.read_bytes()).hexdigest()
        report=inspect(self.source);self.assertEqual(report['exporter_table_count'],len(source_columns()));self.assertFalse(report['production_migration_allowed'])
        by_name={r['table']:r for r in report['tables']}
        self.assertEqual(by_name['orders']['rows'],24);self.assertEqual(by_name['contacts']['disposition'],'exported');self.assertEqual(by_name['sessions']['disposition'],'security_recreate')
        self.assertIn('password',by_name['users']['excluded_columns']);self.assertIn('phone',by_name['clients']['exported_columns']);self.assertNotIn('DemoAdmin!2026',json.dumps(report));self.assertNotIn('client1@example.invalid',json.dumps(report));self.assertEqual(before,hashlib.sha256(self.source.read_bytes()).hexdigest())
    def test_combined_mapping_and_conditional_fields(self):
        report=inspect(self.source); by_name={r['table']:r for r in report['tables']}
        self.assertEqual(report['combined_mapped_table_count'],len(source_columns())+1)
        self.assertEqual(by_name['contacts']['excluded_columns'],[])
        self.assertEqual(by_name['contacts']['base_exported_columns'],[])
        self.assertIn('phone',by_name['contacts']['profile_exported_columns'])
        self.assertEqual(by_name['clients']['profile_conditional_columns'],['inn','kpp','updated'])
        self.assertIn('inn',by_name['clients']['exported_columns'])
        self.assertEqual(by_name['clients']['excluded_columns'],[])
        self.assertEqual(by_name['clients']['disposition'],'exported')
        self.assertEqual(report['partial_table_count'],3)
    def test_profile_schema_drift_refused(self):
        with closing(sqlite3.connect(self.source)) as db,db:db.execute('ALTER TABLE contacts RENAME COLUMN position TO role')
        with self.assertRaisesRegex(ValueError,'Unexpected source schema for contacts'):inspect(self.source)
    def test_working_database_refused(self):
        with closing(sqlite3.connect(self.source)) as db,db:db.execute("UPDATE meta SET value='local' WHERE key='mode'")
        with self.assertRaises(ValueError):inspect(self.source)
if __name__=='__main__':unittest.main(verbosity=2)
