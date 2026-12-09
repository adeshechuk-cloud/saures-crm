import sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import pilot_backup as b

GOOD='postgresql://saures_demo:test-password@127.0.0.1:55432/saures_demo?schema=saures_pilot'
PASSWORD='example-only-password-123'
DUMP=b'PGDMP synthetic mock archive not a real pg_dump'

class BackupTests(unittest.TestCase):
    def test_roundtrip_random_and_authentication(self):
        one=b.seal(DUMP,PASSWORD);two=b.seal(DUMP,PASSWORD)
        self.assertNotEqual(one,two);self.assertEqual(b.unseal(one,PASSWORD),DUMP)
        for blob,pw in [(one,'incorrect-password-123'),(one[:-1]+bytes([one[-1]^1]),PASSWORD),(one[:len(b.MAGIC)]+bytes(32)+one[len(b.MAGIC)+32:],PASSWORD),(one[:20],PASSWORD)]:
            with self.assertRaises(b.BackupError):b.unseal(blob,pw)
    def test_format_and_limits(self):
        for data,pw in [(b'not pg',PASSWORD),(DUMP,'short')]:
            with self.assertRaises(b.BackupError):b.seal(data,pw)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'data';p.write_bytes(b'12345')
            with self.assertRaises(b.BackupError):b.read_bounded(p,4)
    def test_exclusive_destination(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'copy';b.exclusive_write(p,b'one')
            with self.assertRaises(FileExistsError):b.exclusive_write(p,b'two')
            self.assertEqual(p.read_bytes(),b'one')
            if sys.platform!='win32':self.assertEqual(p.stat().st_mode&0o777,0o600)
    def test_database_allowlist_and_pg_env(self):
        with patch.dict('os.environ',{'PGHOST':'external.invalid','PGSERVICE':'other'}):
            env=b.db_env(GOOD);self.assertNotIn('PGHOST',env);self.assertNotIn('PGSERVICE',env);self.assertEqual(env['PGPASSWORD'],'test-password')
        with self.assertRaises(b.GateError):b.db_env(GOOD.replace('127.0.0.1','external.invalid'))
    def test_backup_command_and_no_sessions(self):
        def fake(tool,args,env):
            self.assertEqual(tool,'pg_dump');self.assertIn('--schema=saures_pilot',args)
            for table in b.SESSION_TABLES:self.assertIn('--exclude-table-data=saures_pilot.'+table,args)
            Path(args[args.index('--file')+1]).write_bytes(DUMP)
        with tempfile.TemporaryDirectory() as d,patch.object(b,'ensure_free_port'),patch.object(b,'require_database') as db,patch.object(b,'psql'),patch.object(b,'run',side_effect=fake):
            p=Path(d)/'demo.enc';b.backup(p,PASSWORD,GOOD);self.assertEqual(b.unseal(p.read_bytes(),PASSWORD),DUMP);self.assertFalse(db.call_args.args[1])
    def test_restore_empty_guard_and_atomic_commands(self):
        with tempfile.TemporaryDirectory() as d,patch.object(b,'ensure_free_port'),patch.object(b,'require_database') as db,patch.object(b,'run') as run,patch.object(b,'psql') as psql:
            p=Path(d)/'demo.enc';p.write_bytes(b.seal(DUMP,PASSWORD));db.side_effect=b.GateError('not fresh')
            with self.assertRaises(b.GateError):b.restore(p,PASSWORD,GOOD)
            run.assert_not_called();psql.assert_not_called();db.side_effect=None
            def check(args,env):
                self.assertIn('--single-transaction',args);self.assertEqual(args.count('-f'),2)
                sql=Path(args[-1]).read_text();self.assertNotIn('COMMIT;',sql);self.assertNotIn('BEGIN TRANSACTION',sql)
                for name in b.SESSION_TABLES:self.assertIn('saures_pilot.'+name,sql)
            psql.side_effect=check;b.restore(p,PASSWORD,GOOD);self.assertTrue(db.call_args.args[1]);self.assertNotIn('--clean',run.call_args.args[1]);self.assertNotIn('--create',run.call_args.args[1])
    def test_same_major_tools_and_inventory(self):
        self.assertIn('pilot_customer_sessions',b.expected_tables().split(','))
        self.assertIn('pilot_internal_actions',b.expected_tables().split(','))
        with patch.object(b,'psql',return_value='160011'),patch.object(b,'run',return_value='pg_dump (PostgreSQL) 16.11'):
            b.check_versions({})
        with patch.object(b,'psql',return_value='170001'):
            with self.assertRaises(b.BackupError):b.check_versions({})
        with patch.object(b,'psql',return_value='160011'),patch.object(b,'run',return_value='pg_dump (PostgreSQL) 17.1'):
            with self.assertRaises(b.BackupError):b.check_versions({})
        with patch.object(b,'psql',side_effect=['saures_demo|saures_demo|t','demo','unexpected']),patch.object(b,'check_versions') as version:
            with self.assertRaises(b.BackupError):b.require_database({},False)
            version.assert_not_called()
    def test_bad_password_cannot_touch_database(self):
        with tempfile.TemporaryDirectory() as d,patch.object(b,'db_env') as db:
            p=Path(d)/'demo.enc';p.write_bytes(b.seal(DUMP,PASSWORD))
            with self.assertRaises(b.BackupError):b.restore(p,'wrong-password-1234',GOOD)
            db.assert_not_called()
if __name__=='__main__':unittest.main(verbosity=2)
