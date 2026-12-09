import unittest, urllib.request, urllib.error, http.cookiejar, json, sqlite3
from datetime import date,timedelta
from contextlib import closing
from pathlib import Path
from test_api import Tests as Base

class PreBeta(unittest.TestCase):
    setUpClass=classmethod(Base.setUpClass.__func__)
    tearDownClass=classmethod(Base.tearDownClass.__func__)
    session=Base.session
    admin=Base.admin
    def db(self):return sqlite3.connect(Path(self.temp.name)/'test.sqlite3',timeout=10)
    def raw(self,login=None,password=None):
        op=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        if login:
            with op.open(urllib.request.Request(self.base+'/auth/login',data=json.dumps({'login':login,'password':password}).encode(),headers={'Content-Type':'application/json'})) as r:self.assertEqual(r.status,200)
        def get(path):
            try:
                with op.open(self.base+path) as r:return r.status,r.read().decode(),r.headers
            except urllib.error.HTTPError as e:
                with e:return e.code,e.read().decode(),e.headers
        return get
    def quote(self,owner=1,tag='print'):
        a=self.admin();cl=a('/clients','POST',{'name':'Demo '+tag+' <script>unsafe</script>','owner_id':owner})[1]
        # Client creation in the old API assigns current user; change through owner route if needed.
        if cl['owner_id']!=owner:
            with closing(self.db()) as c,c:c.execute('UPDATE clients SET owner_id=? WHERE id=?',(owner,cl['id']))
        status,d=a('/sales/deals','POST',{'client_id':cl['id'],'owner_id':owner,'title':'Print test '+tag,'next_action':'Позвонить','next_due':'2030-01-01'});self.assertEqual(status,201,d)
        status,p=a('/products','POST',{'name':'Товар <script>test</script> '+tag,'sku':'PREBETA-'+tag,'retail':10000,'dealer':8000});self.assertEqual(status,201,p)
        status,q=a(f'/sales/deals/{d["id"]}/quotes','POST',{'valid_until':(date.today()+timedelta(days=30)).isoformat(),'terms':'<img src=x onerror=alert(1)>\nДоставка отдельно','items':[{'product_id':p['id'],'quantity':2,'discount_bp':1500}]});self.assertEqual(status,201,q);return q,p
    def test_print_snapshot_and_escape(self):
        q,p=self.quote();a=self.admin();a(f'/products/{p["id"]}','PATCH',{'retail':20000})
        status,html,h=self.raw('admin','DemoAdmin!2026')(f'/local-documents/quotes/{q["id"]}/print')
        self.assertEqual(status,200);self.assertTrue(h['Content-Type'].startswith('text/html'));self.assertEqual(h['Cache-Control'],'no-store');self.assertIn('170,00 ₽',html);self.assertIn('На согласовании',html);self.assertIn('ДЕМОНСТРАЦИОННЫЙ',html);self.assertNotIn('<script>',html);self.assertNotIn('<img src=x',html);self.assertIn('&lt;img src=x',html)
    def test_print_access_and_corrupt_total(self):
        q,_=self.quote(tag='scope');path=f'/local-documents/quotes/{q["id"]}/print'
        self.assertEqual(self.raw()(path)[0],401);self.assertEqual(self.raw('manager','DemoManager!2026')(path)[0],404);self.assertEqual(self.raw('viewer','DemoViewer!2026')(path)[0],403)
        with closing(self.db()) as c,c:c.execute('UPDATE quotes SET total=total+1 WHERE id=?',(q['id'],))
        self.assertEqual(self.raw('admin','DemoAdmin!2026')(path)[0],409)
    def test_print_own_manager_and_expired(self):
        q,_=self.quote(2,'own');path=f'/local-documents/quotes/{q["id"]}/print'
        with closing(self.db()) as c,c:c.execute("UPDATE quotes SET valid_until='2020-01-01' WHERE id=?",(q['id'],))
        status,html,_=self.raw('manager','DemoManager!2026')(path);self.assertEqual(status,200);self.assertIn('срок действия истёк',html)
    def task(self,owner,title):
        s,r=self.admin()('/tasks','POST',{'title':title,'owner_id':owner,'due':'2020-01-01'});self.assertEqual(s,201,r);return r['id']
    def find(self,a,ident,kind='task'):
        for p in range(1,100):
            status,r=a(f'/local-notifications?page={p}');self.assertEqual(status,200,r)
            for i in r['items']:
                if i['kind']==kind and i['id']==ident:return i
            if p*r['size']>=r['total']:return None
        self.fail('unexpected pagination')
    def read(self,a,r,token=True):return a('/local-notifications/read','POST',{k:r[k] for k in ('kind','id','revision')},token)
    def test_notifications_own_and_csrf(self):
        a=self.admin();m=self.session('manager','DemoManager!2026');priv=self.task(1,'Private notification');own=self.task(2,'Own notification');r=self.find(a,priv)
        self.assertIsNone(self.find(m,priv));self.assertIsNone(self.find(a,own));self.assertEqual(self.read(m,r)[0],404);self.assertEqual(self.read(a,r,False)[0],403);self.assertEqual(self.session()('/local-notifications')[0],401);self.assertEqual(self.session('viewer','DemoViewer!2026')('/local-notifications')[0],403)
    def test_notifications_replay_and_stale(self):
        m=self.session('manager','DemoManager!2026');tid=self.task(2,'Read once');r=self.find(m,tid);self.assertFalse(r['read']);self.assertEqual(self.read(m,r)[0],200);self.assertEqual(self.read(m,r)[0],200);self.assertTrue(self.find(m,tid)['read']);self.assertEqual(m(f'/tasks/{tid}')[1]['status'],'Открыта')
        with closing(self.db()) as c:self.assertEqual(c.execute('SELECT count(*) FROM local_notification_reads WHERE user_id=2 AND kind="task" AND source_id=?',(tid,)).fetchone()[0],1)
        self.assertEqual(m(f'/tasks/{tid}','PATCH',{'title':'Updated notice'})[0],200);self.assertEqual(self.read(m,r)[0],409);self.assertFalse(self.find(m,tid)['read']);m(f'/tasks/{tid}','PATCH',{'status':'Выполнена'});self.assertIsNone(self.find(m,tid))
    def test_notifications_pagination(self):
        m=self.session('manager','DemoManager!2026')
        with closing(self.db()) as c,c:
            for i in range(35):c.execute("INSERT INTO tasks(title,owner_id,due,status,created,updated) VALUES(?,2,'2018-01-01','Открыта','2018','2018')",(f'page-{i}',))
        a=m('/local-notifications')[1];b=m('/local-notifications?page=2')[1];self.assertEqual(len(a['items']),30);self.assertEqual(a['total'],b['total']);self.assertFalse({(r['kind'],r['id']) for r in a['items']}&{(r['kind'],r['id']) for r in b['items']});self.assertEqual(m('/local-notifications?page=-1')[0],400)

if __name__=='__main__':unittest.main(verbosity=2)
