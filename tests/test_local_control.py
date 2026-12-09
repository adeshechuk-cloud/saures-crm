import unittest, sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from pathlib import Path
from contextlib import closing
import test_api as base

class ControlTests(unittest.TestCase):
    setUpClass=classmethod(base.Tests.setUpClass.__func__)
    tearDownClass=classmethod(base.Tests.tearDownClass.__func__)
    session=base.Tests.session
    admin=base.Tests.admin
    def db(self):return sqlite3.connect(Path(self.temp.name)/'test.sqlite3',timeout=10)
    def task(self,owner=2,title='Control test',due='2020-01-01'):
        return self.admin()('/tasks','POST',dict(title=title,owner_id=owner,due=due))[1]['id']
    def deal(self,owner=2):
        with closing(self.db()) as c,c:
            return c.execute('''INSERT INTO deals(client_id,owner_id,title,pipeline,stage,need,next_action,next_due,created,updated) VALUES(1,?,'Control deal','B2B','Переговоры','','Уточнить контрольный срок','2020-01-01','2020-01-01','2020-01-01')''',(owner,)).lastrowid
    def get(self,a,group,id):
        for p in range(1,100):
            status,d=a(f'/local-control?group={group}&page={p}');self.assertEqual(status,200)
            for r in d['items']:
                if r['id']==id:return r
            if p*d['size']>=d['total']:break
        self.fail(f'{group} #{id} not found')
    def action(self,a,kind,r,token=True):return a('/local-control/action','POST',dict(kind=kind,id=r['id'],revision=r['revision']),token)
    def test_auth_and_scope(self):
        self.assertEqual(self.session()('/local-control')[0],401)
        self.assertEqual(self.session('viewer','DemoViewer!2026')('/local-control')[0],403)
        a=self.admin();m=self.session('manager','DemoManager!2026');tid=self.task(1,'Private admin task control')
        r=self.get(a,'tasks',tid)
        self.assertNotIn(tid,[x['id'] for x in m('/local-control')[1]['items']])
        self.assertEqual(self.action(m,'complete_task',r)[0],404)
        self.assertEqual(self.action(a,'complete_task',r,False)[0],403)
        for q in ('page=0','page=x','group=other'):
            self.assertEqual(a('/local-control?'+q)[0],400)
    def test_complete_replay_and_audit(self):
        a=self.admin();tid=self.task();r=self.get(a,'tasks',tid)
        self.assertEqual(self.action(a,'complete_task',r)[1]['result'],'completed')
        self.assertEqual(self.action(a,'complete_task',r)[1]['result'],'already_completed')
        self.assertEqual(a(f'/tasks/{tid}')[1]['status'],'Выполнена')
        with closing(self.db()) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM audit WHERE entity='tasks' AND entity_id=? AND action='complete'",(tid,)).fetchone()[0],1)
    def test_stale_and_future_task(self):
        a=self.admin();tid=self.task();r=self.get(a,'tasks',tid)
        self.assertEqual(a(f'/tasks/{tid}','PATCH',{'due':'2099-01-01'})[0],200)
        self.assertEqual(self.action(a,'complete_task',r)[0],409)
        self.assertEqual(a(f'/tasks/{tid}')[1]['status'],'Открыта')
    def test_followup_concurrent_and_completed(self):
        a=self.admin();did=self.deal();r=self.get(a,'deals',did);self.assertIsNone(r['linked'])
        sessions=[self.session('manager','DemoManager!2026') for _ in range(2)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            out=list(pool.map(lambda s:self.action(s,'deal_followup',r),sessions))
        self.assertEqual([x[0] for x in out],[200,200]);self.assertEqual({x[1]['result'] for x in out},{'created','existing'})
        tid=out[0][1]['task_id'];self.assertEqual(tid,out[1][1]['task_id'])
        task=self.get(a,'tasks',tid);self.action(a,'complete_task',task)
        self.assertEqual(self.action(a,'deal_followup',r)[1],{'task_id':tid,'result':'existing'})
        with closing(self.db()) as c:self.assertEqual(c.execute('SELECT count(*) FROM deal_tasks WHERE deal_id=?',(did,)).fetchone()[0],1)
    def test_deal_stale_and_scope(self):
        a=self.admin();m=self.session('manager','DemoManager!2026');did=self.deal(1);r=self.get(a,'deals',did)
        self.assertEqual(self.action(m,'deal_followup',r)[0],404)
        with closing(self.db()) as c,c:c.execute("UPDATE deals SET stage='Успешна' WHERE id=?",(did,))
        self.assertEqual(self.action(a,'deal_followup',r)[0],409)
    def test_sla_and_pagination(self):
        a=self.admin()
        with closing(self.db()) as c,c:
            for i in range(30):c.execute("INSERT INTO tasks(title,owner_id,due,status,created,updated) VALUES(?,2,'2019-01-01','Открыта','2019','2019')",(f'page {i}',))
            tid=c.execute("INSERT INTO service_tickets(client_id,owner_id,title,description,category,priority,status,first_due,created,updated) VALUES(1,2,'SLA marker','Private details','Связь','P1','Новая','2020-01-01T00:00:00+00:00','2020','2020')").lastrowid
        d=a('/local-control')[1];e=a('/local-control?page=2')[1];self.assertEqual(len(d['items']),25);self.assertFalse(set(x['id'] for x in d['items']) & set(x['id'] for x in e['items']));self.assertEqual(d['counts']['tasks'],e['total'])
        r=self.get(a,'tickets',tid);self.assertEqual(r['priority'],'P1');self.assertNotIn('description',r)
        with closing(self.db()) as c,c:c.execute("UPDATE service_tickets SET first_response='2020-01-01T01:00:00+00:00' WHERE id=?",(tid,))
        self.assertNotIn(tid,[x['id'] for x in a('/local-control?group=tickets')[1]['items']])
if __name__=='__main__':unittest.main(verbosity=2)
