"""Real PostgreSQL restore rehearsal. Manual GitHub-hosted CI only, not a local test.
Two temporary containers with random names; the original schema is never dropped.
"""
from __future__ import annotations
import contextlib, os, secrets, socket, subprocess, sys, tempfile, time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import pilot_backup as b
from pilot_launch import make_url
from build_gate import ROOT, NEXT, GateError


def docker(args,env):
    p=subprocess.run(['docker',*args],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=180,check=False,text=True)
    if p.returncode:raise RuntimeError('Docker operation failed: '+args[0])
    return p.stdout.strip()

@contextlib.contextmanager
def temporary_db(password):
    with socket.socket() as sock:
        if sock.connect_ex(('127.0.0.1',55432))==0:raise RuntimeError('Port 55432 occupied')
    env={k:v for k,v in os.environ.items() if not k.startswith('DOCKER_')}
    env['POSTGRES_PASSWORD']=password
    # Explicit local Docker context; remove only the container this invocation created.
    name='saures-backup-ci-'+secrets.token_hex(8)
    cid=docker(['--context','default','run','--rm','-d','--name',name,'-p','127.0.0.1:55432:5432','-e','POSTGRES_PASSWORD','-e','POSTGRES_USER=saures_demo','-e','POSTGRES_DB=saures_demo','postgres:16'],env)
    try:
        pg=b.db_env(make_url(password));deadline=time.monotonic()+70
        while time.monotonic()<deadline:
            try:
                b.require_database(pg,True);break
            except (b.BackupError,GateError):time.sleep(1)
        else:raise RuntimeError('Fresh database did not become ready')
        yield pg
    finally:
        docker(['--context','default','stop',cid],env)


def run():
    if os.environ.get('GITHUB_ACTIONS')!='true' or os.environ.get('RUNNER_ENVIRONMENT')!='github-hosted':
        raise RuntimeError('This destructive-container rehearsal is restricted to disposable GitHub-hosted runners')
    password=secrets.token_urlsafe(24);passphrase=secrets.token_urlsafe(32);url=make_url(password)
    with tempfile.TemporaryDirectory(prefix='saures-ci-restore-') as d:
        tmp=Path(d);sqlite=tmp/'demo.sqlite3';sql=tmp/'demo.sql';enc=tmp/'demo.enc'
        subprocess.run([sys.executable,'-c','import sys,server; from pathlib import Path; server.DB=Path(sys.argv[1]); server.init(True)',str(sqlite)],cwd=ROOT,check=True,timeout=120)
        subprocess.run([sys.executable,str(NEXT/'migration/export_demo.py'),str(sqlite),str(sql)],cwd=NEXT,check=True,timeout=120)
        counts="SELECT (SELECT count(*) FROM saures_pilot.clients),(SELECT count(*) FROM saures_pilot.orders),(SELECT sum(total) FROM saures_pilot.orders),(SELECT count(*) FROM saures_pilot.tasks);"
        with temporary_db(password) as pg:
            b.psql(['-f',str(sql)],pg);b.psql(['-f',str(NEXT/'migration/core.sql')],pg)
            b.psql(['-c',"INSERT INTO saures_pilot.pilot_sessions(digest,user_id,expires_at) VALUES ('DEMO-CI',1,now()+interval '1 hour'); INSERT INTO saures_pilot.pilot_partner_sessions(digest,user_id,expires_at) SELECT 'DEMO-PARTNER',id,now()+interval '1 hour' FROM saures_pilot.partner_users ORDER BY id LIMIT 1; INSERT INTO saures_pilot.pilot_customer_accounts(client_id,login,digest) SELECT id,'demo-ci-customer','DEMO-DIGEST' FROM saures_pilot.clients ORDER BY id LIMIT 1; INSERT INTO saures_pilot.pilot_customer_sessions(digest,account_id,expires_at) SELECT 'DEMO-CUSTOMER',id,now()+interval '1 hour' FROM saures_pilot.pilot_customer_accounts WHERE login='demo-ci-customer';"],pg)
            expected=b.psql(['-At','-c',counts],pg)
            b.backup(enc,passphrase,url)
            try:b.restore(enc,passphrase,url)
            except GateError:pass
            else:raise AssertionError('Restore must refuse an existing schema')
        with temporary_db(password) as pg:
            b.restore(enc,passphrase,url)
            if b.psql(['-At','-c',counts],pg)!=expected:raise AssertionError('Restored counts and sums differ')
            for table in b.SESSION_TABLES:
                if b.psql(['-At','-c',f'SELECT count(*) FROM saures_pilot.{table};'],pg)!='0':raise AssertionError('Old session restored')
            b.psql(['-f',str(NEXT/'migration/verify_integrations.sql')],pg)
            if b.psql(['-At','-c',"SELECT count(*) FROM saures_pilot.pilot_customer_accounts WHERE login='demo-ci-customer';"],pg)!='1':raise AssertionError('Account not restored')
        print('PostgreSQL backup/restore rehearsal PASSED; synthetic records only')
if __name__=='__main__':run()
