"""One-shot, explicitly enabled demo follow-up rule for an OS scheduler.
No external effects, no production database, no credentials. Dry run by default.
"""
import argparse, json, sqlite3, sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import server as core
import local_control as control
from run_local_demo import check_db


def run(path, apply=False, limit=20):
    if type(limit) is not int or not 1<=limit<=100:raise ValueError('Limit must be 1–100')
    path=Path(path)
    if not path.is_file():raise ValueError('Existing demo database required')
    check_db(path)
    # Never create a database; use read-only mode for preview.
    uri=path.resolve().as_uri()+'?mode='+('rw' if apply else 'ro')
    with closing(sqlite3.connect(uri,uri=True,timeout=10)) as c,c:
        c.row_factory=sqlite3.Row;c.execute('PRAGMA foreign_keys=ON');c.execute('BEGIN IMMEDIATE' if apply else 'BEGIN')
        if core.row(c,'SELECT value FROM meta WHERE key="mode"')!={'value':'demo'}:raise ValueError('Only demo databases allowed')
        today=datetime.now(timezone.utc).date().isoformat()
        # Do not silently override client assignment or create work for disabled users.
        rows=core.rows(c,'''SELECT d.* FROM deals d JOIN users u ON u.id=d.owner_id JOIN clients cl ON cl.id=d.client_id
        WHERE u.active=1 AND u.role IN ('admin','manager') AND cl.merged_into IS NULL
        AND (u.role='admin' OR cl.owner_id=d.owner_id)
        AND d.stage NOT IN ('Успешна','Проиграна','Отложена') AND d.next_action<>'' AND d.next_due<>'' AND d.next_due<=?
        AND NOT EXISTS (SELECT 1 FROM deal_tasks l JOIN tasks t ON t.id=l.task_id WHERE l.deal_id=d.id AND t.client_id=d.client_id AND t.owner_id=d.owner_id AND t.title=d.next_action AND t.due=d.next_due)
        ORDER BY d.next_due,d.id LIMIT ?''',(today,limit))
        out=[]
        for d in rows:
            if not control.eligible(d,today) or control.linked(c,core,d):continue
            x={'deal_id':d['id'],'result':'planned'}
            if apply:
                tid=core.save(c,'tasks',dict(title=d['next_action'],client_id=d['client_id'],owner_id=d['owner_id'],due=d['next_due'],status='Открыта',notes='Контроль сделки №'+str(d['id'])))
                c.execute('INSERT INTO deal_tasks VALUES(?,?)',(d['id'],tid));core.audit(c,None,'create','tasks',tid,{'source':'local-automation-runner','deal_id':d['id'],'actor':'system-demo'})
                x.update(task_id=tid,result='created')
            out.append(x)
        return {'mode':'apply-demo' if apply else 'preview','date_utc':today,'limit':limit,'items':out,'created':sum(x['result']=='created' for x in out)}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--data-dir',type=Path,default=Path.home()/'SAURES-CRM-Demo');p.add_argument('--apply-demo',action='store_true');p.add_argument('--limit',type=int,default=20);a=p.parse_args()
    try:print(json.dumps(run(a.data_dir/'demo.sqlite3',a.apply_demo,a.limit),ensure_ascii=False,indent=2))
    except (ValueError,RuntimeError,OSError,sqlite3.Error) as e:p.exit(1,f'Error: {e}\n')
if __name__=='__main__':main()
