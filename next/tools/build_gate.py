"""Fail-closed build and integration gate for a disposable SAURES demo database.
No external provider is contacted; --install may contact npm. Never deletes a DB.
"""
from __future__ import annotations
import argparse, contextlib, importlib.util, json, os, secrets, shlex, shutil, socket, subprocess, sys, tempfile, time
from pathlib import Path
from urllib.parse import urlsplit, parse_qsl, unquote, quote
from urllib.request import urlopen
from urllib.error import HTTPError, URLError

NEXT = Path(__file__).resolve().parents[1]
ROOT = NEXT.parent
SUITES = ('smoke','partner-smoke','service-smoke','communication-smoke','stabilization-smoke','integration-smoke','unf-smoke','bitrix-smoke','cloud-smoke','telephony-smoke','mail-smoke','messenger-smoke','cdek-smoke','ai-smoke','isolation-smoke','order-acl-smoke','dashboard-smoke','workspace-smoke','client-profile-smoke')
BASE = 'http://127.0.0.1:8790'
ROLES = ('ADMIN','MANAGER','VIEWER')
class GateError(RuntimeError): pass

def demo_database(url):
    """Only the explicitly dedicated loopback Compose database is accepted."""
    try:
        u = urlsplit(url)
        if (u.scheme not in ('postgresql','postgres') or u.hostname != '127.0.0.1' or u.port != 55432
            or u.path != '/saures_demo' or u.username != 'saures_demo' or not u.password
            or u.fragment or parse_qsl(u.query,keep_blank_values=True) != [('schema','saures_pilot')]):
            raise ValueError()
        p = unquote(u.password)
        if not p or any(c in p for c in '\x00\r\n'): raise ValueError()
        return p
    except (ValueError,TypeError,AttributeError):
        raise GateError('DATABASE_URL must reference only 127.0.0.1:55432/saures_demo, user saures_demo, schema saures_pilot') from None

def preflight():
    pkg = json.loads((NEXT/'package.json').read_text(encoding='utf-8'))
    deps = sorted(set(pkg['dependencies']) | set(pkg['devDependencies']))
    tools = {name:bool(shutil.which(name)) for name in ('node','npm','psql','docker','cargo')}
    version = None
    if tools['node']:
        try: version = subprocess.check_output(['node','--version'],text=True,timeout=5).strip()
        except (OSError,subprocess.SubprocessError): pass
    return {'tools':tools,'node_version':version,'python_version':sys.version.split()[0],
      'missing_direct_dependencies':[name for name in deps if not (NEXT/'node_modules'/name/'package.json').is_file()],
      'package_lock':(NEXT/'package-lock.json').is_file(),'playwright':importlib.util.find_spec('playwright') is not None,
      'openpyxl':importlib.util.find_spec('openpyxl') is not None,
      'full_gate_executed':False}

def check_fresh(output):
    if output.strip() != 'saures_demo|saures_demo|f':
        raise GateError('Database identity differs or saures_pilot schema already exists. Use a fresh disposable database; nothing is dropped.')

def prepare_atomic_import(output, *scripts):
    """Keep the standalone exports, but let psql own the combined transaction."""
    fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
            for script in scripts:
                with script.open(encoding='utf-8') as source:
                    first = next((line for line in source if line.strip() and not line.startswith('--')), '')
                    if first.strip() != 'BEGIN;':
                        raise GateError('Unexpected migration transaction boundaries')
                    committed = False
                    has_body = False
                    for line in source:
                        marker = line.strip()
                        if committed and not marker:
                            continue
                        if committed or marker == 'BEGIN;':
                            raise GateError('Unexpected migration transaction boundaries')
                        if marker == 'COMMIT;':
                            committed = True
                            continue
                        has_body |= bool(marker)
                        stream.write(line)
                    if not committed or not has_body:
                        raise GateError('Unexpected migration transaction boundaries')
    except BaseException:
        output.unlink(missing_ok=True)
        raise

def ensure_free_port():
    with socket.socket() as sock:
        sock.settimeout(.5)
        if sock.connect_ex(('127.0.0.1',8790)) == 0: raise GateError('Port 8790 is already in use; stop the existing service yourself')

def ready(proc, timeout=45):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if proc.poll() is not None: raise GateError('API process exited before readiness')
        try:
            with urlopen(BASE+'/api/pilot/summary',timeout=1): pass
        except HTTPError as e:
            if e.code == 401 and proc.poll() is None: return
        except (URLError,TimeoutError): pass
        time.sleep(.5)
    raise GateError('API readiness timed out')

class Gate:
    def __init__(self,env,logdir):
        self.env=env;self.logdir=logdir;self.stages=[]
        self.logdir.mkdir(parents=True,exist_ok=False)
        self.secret_values=[v for k,v in env.items() if v and (k=='DATABASE_URL' or any(mark in k.upper() for mark in ('PASSWORD','TOKEN','SECRET','API_KEY','PRIVATE_KEY','AUTHORIZATION')))]
        if env.get('DATABASE_URL'):
            with contextlib.suppress(GateError): self.secret_values.append(demo_database(env['DATABASE_URL']))
    def redact(self, text):
        for v in sorted(set(self.secret_values),key=len,reverse=True): text=text.replace(v,'[REDACTED]')
        return text
    def record(self,name,status,detail=''):
        self.stages.append({'stage':name,'status':status,'detail':self.redact(detail)})
        (self.logdir/'report.json').write_text(json.dumps(self.stages,ensure_ascii=False,indent=2),encoding='utf-8')
        print(f'{status}: {name}',flush=True)
    def command(self,name,args,cwd=NEXT,env=None,timeout=300):
        self.record(name,'RUNNING',shlex.join(map(str,args)))
        try:
            p=subprocess.run(args,cwd=cwd,env=env or self.env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=timeout,encoding='utf-8',errors='replace')
            out=self.redact(p.stdout or '')
            (self.logdir/(name+'.log')).write_text(out,encoding='utf-8')
            if p.returncode: raise GateError(f'{name} returned exit code {p.returncode}; see {name}.log')
        except (OSError,subprocess.SubprocessError,GateError) as e:
            self.record(name,'FAILED',str(e));raise GateError(f'{name} failed') from None
        self.record(name,'PASSED');return p.stdout
    @contextlib.contextmanager
    def api(self,name):
        ensure_free_port();self.record(name+'-api','RUNNING')
        with tempfile.TemporaryFile() as raw:
            proc=subprocess.Popen([shutil.which('node') or 'node','dist/api/apps/api/src/main.js'],cwd=NEXT,env=self.env,stdout=raw,stderr=subprocess.STDOUT)
            try:
                ready(proc);self.record(name+'-api','PASSED');yield
            except GateError as e:
                if not any(s['stage']==name+'-api' and s['status']=='PASSED' for s in self.stages): self.record(name+'-api','FAILED',str(e))
                raise
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:proc.kill();proc.wait()
                raw.seek(0);(self.logdir/(name+'-api.log')).write_text(self.redact(raw.read().decode('utf-8','replace')),encoding='utf-8')

def execute(mode,install, *, pitr=False):
    if mode=='prepare' and not sys.stdout.isatty():raise GateError('Prepare mode requires a local interactive terminal for generated demo passwords')
    check=preflight();env=os.environ.copy()
    if sys.version_info<(3,10) or not check['node_version'] or int(check['node_version'].lstrip('v').split('.')[0])<22 or not check['tools']['npm']:
        raise GateError('Python 3.10+ and Node.js 22+ with npm are required')
    if mode in ('full','prepare'):
        password=demo_database(env.get('DATABASE_URL',''))
        if not check['tools']['psql']:raise GateError('psql is required for full gate')
        if mode=='full' and not check['playwright']:raise GateError('Install Python playwright and Chromium before full gate')
        if mode=='full' and not check['openpyxl']:raise GateError('Install openpyxl from requirements-test-local.txt before full gate')
        ensure_free_port()
    else: env['DATABASE_URL']='postgresql://saures_demo:build-only@127.0.0.1:55432/saures_demo?schema=saures_pilot'
    env.update(SAURES_PILOT_DEMO='1',SAURES_PILOT_WEB='1',SAURES_OLLAMA_ENABLED='0',SAURES_PILOT_DOCS='1' if mode=='full' else '0', SAURES_SYNTHETIC_OUTBOX='0', SAURES_SYNTHETIC_AUTH='0', SAURES_PILOT_PORT='8790')
    for role in ROLES: env['PILOT_'+role+'_PASSWORD']=secrets.token_urlsafe(24)
    logdir=NEXT/'.build-gate'/('run-'+time.strftime('%Y%m%d-%H%M%S')+'-'+secrets.token_hex(3));g=Gate(env,logdir)
    print('Evidence:',logdir,flush=True)
    try:
        npm=shutil.which('npm') or 'npm';node=shutil.which('node') or 'node'
        if install:
            # Validate the existing lock before npm can fetch packages or run scripts.
            # No lock means failure, not permission to resolve a new dependency graph.
            g.command('npm-preinstall-lock',[sys.executable,str(NEXT/'tools/supply_chain.py'),'lock',
                str(NEXT),str(g.logdir/'npm-preinstall-inventory.json'),'--lock-only'],cwd=NEXT)
            inputs={NEXT/name:(NEXT/name).read_bytes() for name in ('package.json','package-lock.json')}
            g.command('npm-install',[npm,'ci','--no-audit','--no-fund'],timeout=600)
            if any(path.read_bytes()!=expected for path,expected in inputs.items()):
                raise GateError('npm ci changed the validated dependency manifest or lockfile')
        elif check['missing_direct_dependencies']: raise GateError('Missing dependencies; install them first or use --install')
        g.command('local-tests',[npm,'run','test:all-local'])
        g.command('gate-policy-tests',[sys.executable,'tests/test_gate_policy.py'])
        g.command('candidate-evidence-tests',[sys.executable,'tests/test_candidate_evidence.py'])
        g.command('staging-monitor-alerts', [sys.executable, 'tests/test_staging_monitor.py'])
        g.command('full-build',[npm,'run','build'],timeout=600)
        g.command('auth-break-glass-files', [node, '--test', 'tests/auth-break-glass-files.cjs'])
        if not (NEXT/'dist/web/index.html').is_file() or not (NEXT/'dist/api/apps/api/src/main.js').is_file():raise GateError('Build output missing')
        if mode == 'full':
            g.command('staff-auth-browser', [sys.executable, 'tests/test_staff_auth_browser.py'], timeout=120)
        if mode=='build':g.record('BUILD_GATE','PASSED','No PostgreSQL or browser tests executed');return 0
        pg_env={k:v for k,v in env.items() if not k.startswith('PG')};pg_env['PGPASSWORD']=password
        psql=[shutil.which('psql') or 'psql','-X','--no-password','-h','127.0.0.1','-p','55432','-U','saures_demo','-d','saures_demo','-v','ON_ERROR_STOP=1']
        q="SELECT current_database(),current_user,EXISTS(SELECT 1 FROM pg_namespace WHERE nspname='saures_pilot');"
        check_fresh(g.command('database-identity',psql+['-At','-c',q],env=pg_env))
        with tempfile.TemporaryDirectory(prefix='saures-gate-') as tmp:
            source=Path(tmp)/'demo.sqlite3';sql=Path(tmp)/'demo.sql'
            g.command('seed-demo',[sys.executable,'-c','import sys,server; from pathlib import Path; server.DB=Path(sys.argv[1]); server.init(True)',str(source)],cwd=ROOT)
            if mode=='full':
                g.command('seed-profile-fixture',[sys.executable,'-c',"import sqlite3,sys; from contextlib import closing; c=sqlite3.connect(sys.argv[1]); c.execute(\"INSERT INTO contacts(id,client_id,name,position,phone,email,notes,created,updated) VALUES(987654,1,'DEMO MIGRATION CONTACT','DEMO role','','demo-migration@example.invalid','DEMO note','2026-01-01T10:00:00+00:00','2026-01-02T10:00:00+00:00')\"); c.execute(\"UPDATE clients SET inn='0000000000',kpp='000000000' WHERE id=1\"); c.commit(); c.close()",str(source)])
                g.command('seed-business-fixture',[sys.executable,'-c',
                    "import sqlite3,sys; from pathlib import Path; "
                    "c=sqlite3.connect(sys.argv[1]); "
                    "c.executescript(Path('tests/fixtures_migration_business.sql').read_text(encoding='utf-8')); c.close()",str(source)])
            g.command('migration-coverage',[sys.executable,'migration/migration_coverage.py',str(source)])
            g.command('export-demo',[sys.executable,'migration/export_demo.py',str(source),str(sql)])
            profile_sql=Path(tmp)/'profiles.sql'
            g.command('export-profiles',[sys.executable,'migration/export_profiles.py',str(source),str(profile_sql)])
            import_sql=Path(tmp)/'atomic-import.sql'
            guard = NEXT/'migration/initialize_guard.sql'
            scripts = [guard, sql, NEXT/'migration/core.sql', profile_sql]
            if mode == 'full':
                scripts.append(NEXT/'migration/auth-dev/001_security_challenges.sql')
            scripts.extend(NEXT/'migration/auth-dev'/name for name in ('002_rate_limits.sql', '003_restore_fence.sql'))
            prepare_atomic_import(import_sql, *scripts)
            import_command = psql+['--single-transaction','-f',str(import_sql)]
            if mode=='full':
                g.command('import-demo-atomically',
                    [sys.executable,'tests/concurrent_demo_import.py',*import_command],env=pg_env,timeout=75)
            else:
                g.command('import-demo-atomically',import_command,env=pg_env)
            if mode=='full':
                g.command('verify-business-fixture',psql+['-f','tests/verify_migration_business.sql'],env=pg_env)
                verify="SELECT count(*) FROM saures_pilot.pilot_client_contacts c JOIN saures_pilot.pilot_client_requisites r ON r.client_id=c.client_id WHERE c.id=987654 AND c.client_id=1 AND c.name='DEMO MIGRATION CONTACT' AND c.email='demo-migration@example.invalid' AND r.inn='0000000000' AND r.kpp='000000000';"
                if g.command('verify-profile-fixture',psql+['-At','-c',verify],env=pg_env).strip()!='1':raise GateError('Imported fixture mismatch')
        if mode=='full':
            g.command('core-dev-postgres',[sys.executable,'tests/core_dev_pg.py'],timeout=150)
            g.command('integration-foundation-postgres', [sys.executable, 'tests/core_inbox_pg.py'], timeout=90)
            g.command('synthetic-transfer-postgres', [sys.executable, 'tests/synthetic_transfer_pg.py'], timeout=90)
            g.command('request-transfer-worker-postgres',
                      [sys.executable, 'tests/request_transfer_worker_pg.py'], timeout=90)
            g.command('synthetic-administration-postgres',
                      [sys.executable, 'tests/synthetic_administration_pg.py'], timeout=90)
            g.command('synthetic-incident-postgres',
                      [sys.executable, 'tests/synthetic_incident_pg.py'], timeout=90)
            g.command('core-dev-role-upgrade',[sys.executable,'tests/core_role_upgrade_pg.py'],timeout=150)
            g.command('storage-restore-postgres',
                      [sys.executable, 'tests/storage_restore_pg.py'], timeout=120)
            if pitr:
                pitr_audit_dir = g.logdir / 'break-glass-audit'
                pitr_audit_dir.mkdir(mode=0o700)
                g.command('core-pitr-postgres', [sys.executable, 'tests/core_pitr_pg.py'],
                          env={**env, 'SAURES_PITR_ASSERT_API': '1',
                               'SAURES_PITR_AUDIT_DIR': str(pitr_audit_dir.resolve())}, timeout=180)
            g.command('core-dev-worker',[node,'--test','tests/core-worker-pg.cjs'],timeout=60)
        for i,role in enumerate(ROLES,1):
            g.command('bootstrap-'+role.lower(),[node,'dist/api/apps/api/src/bootstrap.js',str(i),role.lower()],env={**env,'PILOT_USER_PASSWORD':env['PILOT_'+role+'_PASSWORD']})
        if mode=='full':
            env['PILOT_SECURITY_PASSWORD']=secrets.token_urlsafe(24)
            g.secret_values.append(env['PILOT_SECURITY_PASSWORD'])
            g.command('bootstrap-security-test',[node,'dist/api/apps/api/src/bootstrap.js','987653','security-test'],
                env={**env,'PILOT_USER_PASSWORD':env['PILOT_SECURITY_PASSWORD']})
        if mode=='prepare':
            g.command('verify-initial-demo',psql+['-f',str(NEXT/'migration/verify_integrations.sql')],env=pg_env)
            with g.api('prepared-demo'): pass
            g.record('DEMO_PREPARED','PASSED','Fresh synthetic database and API readiness only; no full integration suite')
            print('Local demo accounts (save securely; not stored in evidence):',flush=True)
            for role in ROLES: print(role.lower()+': '+env['PILOT_'+role+'_PASSWORD'],flush=True)
            print('Start with next/START-TARGET-PILOT.ps1 (Windows) or SAURES_PILOT_DEMO=1 SAURES_PILOT_WEB=1 node next/dist/api/apps/api/src/main.js (from project root).',flush=True)
            return 0
        g.command('core-lifecycle-postgres',[sys.executable,'tests/core_lifecycle_pg.py'],timeout=160)
        # Independent fixtures reuse demo accounts. Only the dedicated Auth
        # regression carries rate-limit state across concurrent API instances.
        def reset_fixture_rate_limits(label):
            g.command('reset-fixture-rate-limits-' + label, psql + ['-c',
                "DELETE FROM saures_pilot.pilot_auth_rate_limits "
                "WHERE current_database() = 'saures_demo' AND current_user = 'saures_demo' "
                "AND (SELECT value FROM saures_pilot.meta WHERE key = 'mode') = 'demo';"], env=pg_env)

        for suite in SUITES:
            reset_fixture_rate_limits(suite)
            with g.api(suite):g.command(suite,[node,'tests/'+suite+'.mjs'],timeout=180)
        with tempfile.TemporaryDirectory(prefix='saures-auth-mock-', dir='/tmp') as mock_dir:
            auth_env = {
                'SAURES_SYNTHETIC_AUTH': '1',
                'SAURES_SYNTHETIC_AUTH_KEY_VERSION': 'fixture-1',
                'SAURES_SYNTHETIC_AUTH_KEYS': json.dumps({'fixture-1': secrets.token_hex(32)}),
                'SAURES_SYNTHETIC_AUTH_RATE_KEY': secrets.token_hex(32),
                'SAURES_SYNTHETIC_AUTH_MOCK_DIR': mock_dir,
            }
            g.secret_values.extend(json.loads(auth_env['SAURES_SYNTHETIC_AUTH_KEYS']).values())
            g.secret_values.append(auth_env['SAURES_SYNTHETIC_AUTH_RATE_KEY'])
            env.update(auth_env)
            try:
                reset_fixture_rate_limits('auth-challenges')
                with g.api('auth-challenges'):
                    g.command('auth-challenges', [node, 'tests/auth-challenges.mjs'], timeout=120)
                reset_fixture_rate_limits('staff-auth-live')
                with g.api('staff-auth-live'):
                    g.command('staff-auth-live', [sys.executable, 'tests/staff_auth_live.py'], timeout=180)
            finally:
                env.update(SAURES_SYNTHETIC_AUTH='0')
                for key in set(auth_env) - {'SAURES_SYNTHETIC_AUTH'}:
                    env.pop(key, None)
        reset_fixture_rate_limits('browser')
        with g.api('browser'):g.command('browser-live',[sys.executable,'tests/live_browser.py'],timeout=180)
        with g.api('load'):g.command('load-readonly',[sys.executable,'tests/load_readonly.py'],timeout=180)
        g.command('verify-integrations',psql+['-f',str(NEXT/'migration/verify_integrations.sql')],env=pg_env)
        g.record('FULL_GATE','PASSED','Synthetic local database only; no external provider or production security verification')
        return 0
    except (GateError,OSError) as e:
        g.record({'full':'FULL_GATE','prepare':'DEMO_PREPARED','build':'BUILD_GATE'}[mode],'FAILED',str(e));return 1

def main():
    parser=argparse.ArgumentParser(description=__doc__);mode=parser.add_mutually_exclusive_group();mode.add_argument('--check',action='store_true');mode.add_argument('--build-only',action='store_true');mode.add_argument('--run',action='store_true');mode.add_argument('--prepare',action='store_true',help='Build and prepare a fresh disposable local demo; print new demo passwords once');parser.add_argument('--install',action='store_true');parser.add_argument('--pitr',action='store_true',help='Include the POSIX physical PostgreSQL recovery rehearsal in --run');args=parser.parse_args()
    if args.pitr and not args.run:parser.error('--pitr requires --run')
    if not (args.build_only or args.run or args.prepare):
        if args.install:parser.error('--install requires --build-only, --run or --prepare')
        print(json.dumps(preflight(),indent=2));return 0
    try:return execute('full' if args.run else 'prepare' if args.prepare else 'build',args.install,pitr=args.pitr)
    except GateError as e:print('BLOCKED:',e,file=sys.stderr);return 2
if __name__=='__main__':sys.exit(main())
