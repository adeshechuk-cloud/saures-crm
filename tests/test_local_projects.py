"""HTTP regression: projects, role-scoped reports and atomic task batches."""
import unittest
from datetime import datetime,timezone
from urllib.parse import quote
from concurrent.futures import ThreadPoolExecutor
from test_api import Tests as Base

class Projects(unittest.TestCase):
    setUpClass=classmethod(Base.setUpClass.__func__)
    tearDownClass=classmethod(Base.tearDownClass.__func__)
    session=Base.session;admin=Base.admin
    def client(self,tag,owner=2):
        a=self.admin();s,r=a('/clients','POST',{'name':'Project client '+tag,'owner_id':owner});self.assertEqual(s,201,r);return r['id']
    def deal(self,tag,cid,owner=2,**extra):
        a=self.admin();s,r=a('/sales/deals','POST',dict(client_id=cid,owner_id=owner,title='Project deal '+tag,pipeline='B2B',next_action='Подготовить КП',next_due='2030-01-01',**extra));self.assertEqual(s,201,r);return r
    def data(self,cid,tag='test',**extra):return dict(client_id=cid,title='Project '+tag,direction='ЖКХ',stage='Подготовка',sites=60,target_date='2030-01-01',notes='Demo',**extra)
    def create(self,cid,tag='test'):
        s,r=self.admin()('/local-projects','POST',self.data(cid,tag));self.assertEqual(s,201,r);return r
    def path(self,p):return '/local-projects/'+str(p['id'])
    def patch(self,p,**changes):return {**{k:p[k] for k in ('revision','title','direction','stage','sites','target_date','notes')},**changes}
    def test_create_update_link(self):
        cid=self.client('basic');p=self.create(cid,'basic');d=self.deal('basic',cid);m=self.session('manager','DemoManager!2026');path=self.path(p)
        s,r=m(path+'/deals','POST',{'revision':1,'deal_id':d['id']});self.assertEqual(s,200,r);self.assertEqual(r['revision'],2);self.assertEqual(m(path)[1]['deals'][0]['id'],d['id'])
        s,r=m(path,'POST',self.patch(r,stage='Реализация',sites=61));self.assertEqual(s,200,r);self.assertEqual(r['sites'],61);self.assertEqual(r['revision'],3)
        self.assertEqual(m(path,'POST',self.patch(p))[0],409);self.assertIn(p['id'],[x['id'] for x in m('/local-projects?stage='+quote('Реализация'))[1]['items']])
    def test_scope_and_links(self):
        cid=self.client('foreign',1);p=self.create(cid,'foreign');d=self.deal('foreign',cid,1);a=self.admin();m=self.session('manager','DemoManager!2026');v=self.session('viewer','DemoViewer!2026')
        self.assertEqual(m(self.path(p))[0],404);self.assertEqual(m('/local-projects','POST',self.data(cid))[0],404);self.assertEqual(v('/local-projects')[0],403)
        own=self.client('own');q=self.create(own,'own');self.assertEqual(m(self.path(q)+'/deals','POST',{'revision':1,'deal_id':d['id']})[0],404)
        foreign=self.deal('foreign-owner',own,1);self.assertEqual(a(self.path(q)+'/deals','POST',{'revision':1,'deal_id':foreign['id']})[0],200);self.assertEqual(m(self.path(q))[1]['deals'],[])
        self.assertEqual(a(f'/clients/{own}','PATCH',{'owner_id':1})[0],200);self.assertEqual(m(self.path(q))[0],404)
    def test_validation_closing_unique(self):
        cid=self.client('validate');a=self.admin();x=self.data(cid);self.assertEqual(a('/local-projects','POST',{**x,'sites':True})[0],400);self.assertEqual(a('/local-projects','POST',{**x,'target_date':'2030-02-31'})[0],400)
        p=self.create(cid,'unique1');q=self.create(cid,'unique2');d=self.deal('unique',cid);self.assertEqual(a(self.path(p)+'/deals','POST',{'revision':1,'deal_id':d['id']})[0],200);self.assertEqual(a(self.path(q)+'/deals','POST',{'revision':1,'deal_id':d['id']})[0],409)
        s,r=a(self.path(q),'POST',self.patch(q,stage='Завершён'));self.assertEqual(s,200,r);self.assertEqual(a(self.path(q),'POST',self.patch(r,stage='Реализация'))[0],409)
    def test_merge_project(self):
        src=self.client('merge-src');dst=self.client('merge-dst');p=self.create(src,'merge');d=self.deal('merge',src);a=self.admin();self.assertEqual(a(self.path(p)+'/deals','POST',{'revision':1,'deal_id':d['id']})[0],200)
        self.assertEqual(a('/clients/merge','POST',{'source_id':src,'target_id':dst})[0],200);s,r=a(self.path(p));self.assertEqual(s,200,r);self.assertEqual((r['client_id'],r['revision'],r['deals'][0]['id']),(dst,3,d['id']))
    def test_report_and_dates(self):
        cid=self.client('report-own');self.create(cid,'report-own');other=self.client('report-other',1);self.create(other,'report-other');a=self.admin();m=self.session('manager','DemoManager!2026');v=self.session('viewer','DemoViewer!2026');day=datetime.now(timezone.utc).date().isoformat();path='/local-report?from='+day+'&to='+day
        s,x=a(path);self.assertEqual(s,200,x);s,y=m(path);self.assertEqual(s,200,y);self.assertGreater(sum(r['count'] for r in x['projects']),sum(r['count'] for r in y['projects']));self.assertEqual(y['scope'],'own');self.assertEqual(v(path)[0],403);self.assertEqual(m('/local-report?from=2030-02-01&to=2030-01-01')[0],400);self.assertEqual(a('/local-report?from=1990-01-01&to=2025-01-01')[0],400)
    def overdue(self,tag,cid):
        # Seed direct SQL only in temporary test DB; regular deal create already creates a task.
        import sqlite3, contextlib
        from pathlib import Path
        with contextlib.closing(sqlite3.connect(Path(self.temp.name)/'test.sqlite3',timeout=10)) as c,c:
            return c.execute("INSERT INTO deals(client_id,owner_id,title,pipeline,stage,need,next_action,next_due,created,updated) VALUES(?,2,?,'B2B','Переговоры','','Связаться','2018-01-01','2018-01-01','2018-01-01')",(cid,tag)).lastrowid
    def batch_payload(self,m,ids):
        r=m('/local-control?group=deals')[1];return {'items':[{'id':x['id'],'revision':x['revision']} for x in r['items'] if x['id'] in ids]}
    def test_batch_atomic_replay(self):
        cid=self.client('batch');ids=[self.overdue('Batch '+str(i),cid) for i in range(2)];m=self.session('manager','DemoManager!2026');payload=self.batch_payload(m,ids);self.assertEqual(len(payload['items']),2)
        bad={'items':[payload['items'][0],{**payload['items'][1],'revision':'0'*64}]};self.assertEqual(m('/local-control/batch','POST',bad)[0],409)
        self.assertTrue(all(not x['linked'] for x in m('/local-control?group=deals')[1]['items'] if x['id'] in ids))
        s,r=m('/local-control/batch','POST',payload);self.assertEqual(s,200,r);self.assertEqual(r['created'],2);s,r=m('/local-control/batch','POST',payload);self.assertEqual(s,200,r);self.assertEqual(r['created'],0)
        self.assertEqual(m('/local-control/batch','POST',{'items':[payload['items'][0]]*2})[0],400);self.assertEqual(m('/local-control/batch','POST',payload,False)[0],403)
    def test_batch_concurrent(self):
        cid=self.client('concurrent');ident=self.overdue('Concurrent',cid);m=self.session('manager','DemoManager!2026');n=self.session('manager','DemoManager!2026');payload=self.batch_payload(m,[ident]);self.assertEqual(len(payload['items']),1)
        with ThreadPoolExecutor(2) as pool:r=list(pool.map(lambda s:s('/local-control/batch','POST',payload),[m,n]))
        self.assertEqual([x[0] for x in r],[200,200]);self.assertEqual(sorted(x[1]['created'] for x in r),[0,1])

if __name__=='__main__':unittest.main(verbosity=2)
