from contextlib import closing
import json, tempfile, unittest, urllib.request, urllib.error, subprocess, sys, sqlite3
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import desktop_core as core
import server

class DesktopCore(unittest.TestCase):
    def test_settings_and_address(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            self.assertEqual(core.load_config(root)['mode'],'demo')
            d=core.save_config(root,{'mode':'remote','address':'https://crm.example.invalid:443','password':'secret'})
            self.assertEqual(d['address'],'https://crm.example.invalid:443/')
            self.assertNotIn('secret',(root/'settings.json').read_text())
            self.assertEqual(core.load_config(root),d)
            for url in ('http://crm.example.invalid','https://user:pw@host','https://host/path','https://host?x=1','https://host\\x','https://host:99999','https://host#x'):
                with self.subTest(url=url),self.assertRaises(ValueError):core.remote_url(url)
            with self.assertRaises(ValueError):core.config('bad')
            self.assertNotEqual(core.db_path(root,'demo'),core.db_path(root,'local'))
    def test_single_instance(self):
        with tempfile.TemporaryDirectory() as td:
            with core.instance_lock(Path(td)):
                with self.assertRaises(RuntimeError):
                    with core.instance_lock(Path(td)):pass
            with core.instance_lock(Path(td)):pass
    def test_local_server_and_modes(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); original=server.DB
            self.assertTrue(core.needs_password(core.db_path(root,'local')))
            with self.assertRaises(ValueError):
                with core.local_server(root,'local','short'):pass
            with core.local_server(root,'local','LongTestPassword!2026') as url:
                self.assertTrue(url.startswith('http://127.0.0.1:'))
                with urllib.request.urlopen(url+'api/v1/health',timeout=5) as r:self.assertEqual(json.load(r)['version'],server.VERSION)
                with urllib.request.urlopen(url,timeout=5) as r:self.assertIn(b'SAURES CRM',r.read())
                req=urllib.request.Request(url+'api/v1/health',headers={'Host':'evil.example'})
                with self.assertRaises(urllib.error.HTTPError) as err:urllib.request.urlopen(req,timeout=5)
                self.assertEqual(err.exception.code,403)
                req=urllib.request.Request(url+'api/v1/auth/login',data=b'{}',headers={'Origin':'https://evil.example'})
                with self.assertRaises(urllib.error.HTTPError) as err:urllib.request.urlopen(req,timeout=5)
                self.assertEqual(err.exception.code,403)
            self.assertEqual(server.DB,original)
            self.assertFalse(core.needs_password(core.db_path(root,'local')))
            with core.local_server(root,'local'):pass
            with core.local_server(root,'demo'):pass
            for mode,count in [('demo',80),('local',0)]:
                with closing(sqlite3.connect(core.db_path(root,mode))) as c:self.assertEqual(c.execute('SELECT count(*) FROM clients').fetchone()[0],count)
            self.assertFalse((root/'settings.json').exists())
    def test_backup_restore(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            with core.local_server(root,'demo'):pass
            archive=root/'backup.zip'; target=root/'restored.sqlite3'
            core.backup(root,'demo',archive); core.restore_copy(archive,target,'demo')
            with self.assertRaises(FileExistsError):core.restore_copy(archive,core.db_path(root,'demo'),'demo')
            with closing(sqlite3.connect(target)) as c:self.assertEqual(c.execute('SELECT count(*) FROM clients').fetchone()[0],80)
    def test_smoke_cli(self):
        with tempfile.TemporaryDirectory() as td:
            report=Path(td)/'result.json'
            p=subprocess.run([sys.executable,str(ROOT/'desktop_app.py'),'--self-test',str(report)],capture_output=True,timeout=20)
            self.assertEqual(p.returncode,0,p.stderr.decode(errors='replace'))
            d=json.loads(report.read_text());self.assertEqual(d['status'],'ok');self.assertFalse(d['gui_tested'])
