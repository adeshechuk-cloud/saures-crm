"""HTTP regression: version issuance, immutable prices, scope and concurrent retries."""
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date,timedelta
from contextlib import closing
import test_prebeta

class Revisions(unittest.TestCase):
    setUpClass=classmethod(test_prebeta.PreBeta.setUpClass.__func__)
    tearDownClass=classmethod(test_prebeta.PreBeta.tearDownClass.__func__)
    session=test_prebeta.PreBeta.session
    admin=test_prebeta.PreBeta.admin
    db=test_prebeta.PreBeta.db
    quote=test_prebeta.PreBeta.quote
    raw=test_prebeta.PreBeta.raw
    def body(self):return {'valid_until':(date.today()+timedelta(days=45)).isoformat(),'terms':'Новые условия'}
    def path(self,q):return f'/local-documents/quotes/{q["id"]}'
    def test_revision_preserves_snapshot_and_requires_approval(self):
        q,p=self.quote(tag='rev');a=self.admin();old=f'/sales/quotes/{q["id"]}'
        self.assertEqual(a(old+'/approve','POST',{})[0],200)
        a(f'/products/{p["id"]}','PATCH',{'retail':99000})
        status,r=a(self.path(q)+'/revise','POST',self.body());self.assertEqual(status,201,r)
        new=a(f'/sales/quotes/{r["id"]}')[1];self.assertEqual(new['version'],2);self.assertEqual(new['total'],q['total']);self.assertEqual(new['status'],'На согласовании');self.assertEqual(new['items'][0]['unit_price'],q['items'][0]['unit_price']);self.assertEqual(new['terms'],self.body()['terms'])
        self.assertEqual(a(old)[1]['status'],'Заменено');self.assertEqual(a(old+'/order','POST',{})[0],409)
        self.assertEqual(a(f'/sales/quotes/{new["id"]}/order','POST',{})[0],409)
        self.assertEqual(a(f'/sales/quotes/{new["id"]}/approve','POST',{})[0],200)
        self.assertEqual(a(f'/sales/quotes/{new["id"]}/order','POST',{})[0],201)
        history=a(self.path(q)+'/versions')[1];self.assertEqual(history['total'],2);self.assertEqual(history['items'][0]['source_id'],q['id']);self.assertEqual(history['items'][1]['status'],'Заменено')
        self.assertEqual(self.raw('admin','DemoAdmin!2026')(self.path(q)+'/print')[0],200)
    def test_retry_concurrent_and_conflict(self):
        q,_=self.quote(tag='retry');path=self.path(q)+'/revise';a,b=self.admin(),self.admin()
        with ThreadPoolExecutor(2) as pool:r=list(pool.map(lambda s:s(path,'POST',self.body()),[a,b]))
        self.assertEqual(sorted(x[0] for x in r),[200,201]);self.assertEqual(r[0][1]['id'],r[1][1]['id']);self.assertEqual(a(path,'POST',{**self.body(),'terms':'Other'})[0],409)
        self.assertEqual(a(self.path(q)+'/versions')[1]['total'],2)
        with closing(self.db()) as c:self.assertEqual(c.execute('SELECT count(*) FROM local_quote_revisions WHERE source_id=?',(q['id'],)).fetchone()[0],1)
    def test_scope_and_csrf(self):
        q,_=self.quote(tag='privacy');p=self.path(q);m=self.session('manager','DemoManager!2026');v=self.session('viewer','DemoViewer!2026');a=self.admin()
        self.assertEqual(m(p+'/versions')[0],404);self.assertEqual(m(p+'/revise','POST',self.body())[0],404);self.assertEqual(v(p+'/versions')[0],403);self.assertEqual(a(p+'/revise','POST',self.body(),False)[0],403)
        own,_=self.quote(2,'ownrev');self.assertEqual(m(self.path(own)+'/revise','POST',self.body())[0],201)
    def test_corruption_blocks_approval_and_revision(self):
        q,_=self.quote(tag='corrupt');a=self.admin();path=f'/sales/quotes/{q["id"]}'
        with closing(self.db()) as c,c:c.execute('UPDATE quote_items SET line_total=line_total+1 WHERE quote_id=?',(q['id'],))
        self.assertEqual(a(path+'/approve','POST',{})[0],409);self.assertEqual(a(self.path(q)+'/revise','POST',self.body())[0],409);self.assertEqual(a(path+'/order','POST',{})[0],409)
    def test_approved_corruption_cannot_create_order(self):
        q,_=self.quote(tag='approved-corrupt');a=self.admin();path=f'/sales/quotes/{q["id"]}'
        self.assertEqual(a(path+'/approve','POST',{})[0],200)
        with closing(self.db()) as c,c:c.execute('UPDATE quotes SET total=total+1 WHERE id=?',(q['id'],))
        self.assertEqual(a(path+'/order','POST',{})[0],409)
        self.assertIsNone(a(path)[1]['order_id'])
    def test_old_version_and_invalid_date(self):
        q,_=self.quote(tag='old');a=self.admin();path=self.path(q)+'/revise'
        self.assertEqual(a(path,'POST',{**self.body(),'valid_until':'2026-02-31'})[0],400)
        status,r=a(path,'POST',self.body());self.assertEqual(status,201)
        newer=a(f'/sales/quotes/{r["id"]}')[1];status,r2=a(self.path(newer)+'/revise','POST',self.body());self.assertEqual(status,201)
        self.assertEqual(a(path,'POST',self.body())[1]['id'],newer['id']);self.assertNotEqual(newer['id'],r2['id'])
    def test_converted_cannot_revive(self):
        q,_=self.quote(tag='ordered');a=self.admin();old=f'/sales/quotes/{q["id"]}'
        self.assertEqual(a(old+'/approve','POST',{})[0],200);self.assertEqual(a(old+'/order','POST',{})[0],201)
        self.assertEqual(a(self.path(q)+'/revise','POST',self.body())[0],409)

if __name__=='__main__':unittest.main(verbosity=2)
