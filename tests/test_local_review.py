import json, sqlite3, tempfile, unittest, sys
from contextlib import closing
from pathlib import Path
from urllib.parse import urlencode
import test_api as base_api
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import demo_ops, server
from desktop_core import instance_lock

class SearchTests(unittest.TestCase):
    setUpClass=classmethod(base_api.Tests.setUpClass.__func__)
    tearDownClass=classmethod(base_api.Tests.tearDownClass.__func__)
    session=base_api.Tests.session
    admin=base_api.Tests.admin
    def query(self,call,q):return call('/local-search?'+urlencode({'q':q}))
    def test_auth_validation_and_literal(self):
        self.assertEqual(self.query(self.session(),'Москва')[0],401)
        a=self.admin()
        for q in ('','x'*121,'x\ny'):self.assertEqual(self.query(a,q)[0],400)
        for q in ("%' OR 1=1 --",'__unlikely__'):self.assertEqual(self.query(a,q),(200,{'query':q.casefold(),'groups':[],'limit_per_group':10}))
    def test_russian_case_and_limit(self):
        a=self.admin();status,d=self.query(a,'ДЕМО-КОМПАНИЯ');self.assertEqual(status,200)
        g=next(x for x in d['groups'] if x['kind']=='clients');self.assertEqual(len(g['items']),10);self.assertTrue(g['more'])
        self.assertEqual(self.query(a,'демо-компания')[1],d)
    def test_exact_id_and_role_scope(self):
        a=self.admin();d=self.query(a,'#24')[1];g=next(x for x in d['groups'] if x['kind']=='orders');self.assertEqual([x['id'] for x in g['items']],[24])
        self.assertEqual(a('/tasks','POST',{'title':'Secret admin-only review marker','owner_id':1})[0],201)
        self.assertTrue(self.query(a,'Secret admin-only review marker')[1]['groups'])
        m=self.session('manager','DemoManager!2026');v=self.session('viewer','DemoViewer!2026')
        self.assertFalse(self.query(m,'Secret admin-only review marker')[1]['groups'])
        self.assertFalse(self.query(v,'Secret admin-only review marker')[1]['groups'])
        self.assertTrue(all(g['kind'] in ('clients','products') for g in self.query(v,'#1')[1]['groups']))
    def test_products_and_no_private_fields(self):
        a=self.admin();status,d=self.query(a,'R1');self.assertEqual(status,200);self.assertTrue(any(g['kind']=='products' for g in d['groups']))
        for g in d['groups']:
            for r in g['items']:self.assertEqual(set(r),{'id','title','subtitle','status'})

class OpsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)/'original';self.root.mkdir();self.old=server.DB;server.DB=self.root/'demo.sqlite3';server.init(demo=True)
    def tearDown(self):server.DB=self.old;self.tmp.cleanup()
    def test_backup_restore_preserves_data_and_revokes_sessions(self):
        with server.connect() as c:
            c.execute("UPDATE clients SET name='Demo backup marker' WHERE id=1")
            c.execute("INSERT INTO sessions VALUES('fake-hash',1,'fake-csrf','2099-01-01')")
        m=demo_ops.operate('backup',self.root);p=Path(m['archive']);self.assertTrue(p.exists());self.assertEqual(demo_ops.operate('verify',self.root,p)['sha256'],m['sha256'])
        dest=Path(self.tmp.name)/'restored';demo_ops.operate('restore',self.root,p,dest)
        with closing(sqlite3.connect(dest/'demo.sqlite3')) as c:
            self.assertEqual(c.execute('SELECT name FROM clients WHERE id=1').fetchone()[0],'Demo backup marker');self.assertEqual(c.execute('SELECT count(*) FROM sessions').fetchone()[0],0)
        with server.connect() as c:self.assertEqual(c.execute('SELECT count(*) FROM sessions').fetchone()[0],1)
        with self.assertRaises(ValueError):demo_ops.operate('restore',self.root,p,dest)
    def test_lock_and_target_guard(self):
        with instance_lock(self.root):
            with self.assertRaises(RuntimeError):demo_ops.operate('backup',self.root)
        p=Path(demo_ops.operate('backup',self.root)['archive'])
        with self.assertRaises(ValueError):demo_ops.operate('restore',self.root,p,self.root)
        with self.assertRaises(FileExistsError):demo_ops.operate('backup',self.root,p)
        self.assertEqual(demo_ops.operate('doctor',self.root)['integrity'],'ok')
    def test_non_demo_is_refused(self):
        with server.connect() as c:c.execute("UPDATE meta SET value='local' WHERE key='mode'")
        with self.assertRaises(RuntimeError):demo_ops.operate('backup',self.root)
if __name__=='__main__':unittest.main(verbosity=2)
