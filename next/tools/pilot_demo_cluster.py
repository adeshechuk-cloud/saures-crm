"""Own a persistent, explicit synthetic-only local PostgreSQL cluster on Windows.
No adoption, reset, auto-migration or database/service discovery. Never touches live data.
"""
from __future__ import annotations
import base64,hashlib,hmac,json,os,re,secrets,socket,subprocess,time
from pathlib import Path
import pilot_windows as win
from build_gate import NEXT,GateError,prepare_atomic_import
from integration_keyring import _dpapi,check_path

MAGIC=b'SAURES-LOCAL-SYNTHETIC-DEMO\x01'
BOOTSTRAP='saures_local_bootstrap'
BARE_SCHEMA_SHA256='4b07e8201fa05dc08c9cfa5a29539a2aeb9a61e315055c89096a7fb864879ae6'
BUSINESS_SEED_SHA256='f41beb6d74b6714ee09fa36ff3c1d24236d8e4845946d70f4f4494275bab51b4'
UPDATE_019='updates/019_client_timeline_comments.sql'
UPDATE_019_SHA256='a8ff035105b05dd9073fe66271c9eb0d729fe26d169d2f640d5c073511fc1dfa'
SCRIPT_NAMES=('initialize_guard.sql','schema.sql','core.sql','auth-dev/001_security_challenges.sql','auth-dev/002_rate_limits.sql','auth-dev/003_restore_fence.sql',UPDATE_019)


def update_019_bytes():
    raw=(NEXT/'migration'/UPDATE_019).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=UPDATE_019_SHA256:raise GateError('Managed fresh update 019 differs from approved SQL')
    return raw


def fingerprint():
    h=hashlib.sha256()
    for name in SCRIPT_NAMES:
        raw=update_019_bytes() if name==UPDATE_019 else (NEXT/'migration'/name).read_bytes()
        h.update(name.encode()+b'\0'+raw+b'\0')
    return h.hexdigest()


def business_seed_sql(token):
    """Single transaction with ownership+freshness fence; never an import tool."""
    if not isinstance(token,str) or not re.fullmatch('[0-9a-f]{64}',token):
        raise GateError('Invalid owned DEMO fixture identity')
    raw=(NEXT/'tools/demo-business-seed.sql').read_bytes()
    if hashlib.sha256(raw).hexdigest()!=BUSINESS_SEED_SHA256:
        raise GateError('Synthetic business fixture differs from approved content')
    return ("BEGIN ISOLATION LEVEL SERIALIZABLE;\nSET LOCAL lock_timeout='5s';\n"
            "SET LOCAL statement_timeout='30s';\nSET LOCAL TIME ZONE 'UTC';\n"
            "SET LOCAL saures.local_demo_seed_token='"+token+"';\n"+raw.decode('utf-8')+"\nCOMMIT;\n")


def exclusive_port(port):
    # Reject all TCP listeners (including wildcard/IPv6) before binding.
    if win.listeners(port):raise GateError(f'Port {port} is already occupied; no existing process touched')
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        try:sock.bind((win.HOST,port))
        except OSError:raise GateError(f'Port {port} is not available; no existing process touched') from None


def tool(name):
    exe=win.shutil.which(name)
    if not exe:raise GateError(f'Installed {name} is required; no downloads')
    return str(Path(exe).resolve(strict=True))


def scram_verifier(password):
    # This generated password is high entropy ASCII; no SASLprep transformation.
    salt=secrets.token_bytes(16);iterations=4096
    salted=hashlib.pbkdf2_hmac('sha256',password.encode('ascii'),salt,iterations)
    stored=hashlib.sha256(hmac.new(salted,b'Client Key',hashlib.sha256).digest()).digest()
    server=hmac.new(salted,b'Server Key',hashlib.sha256).digest()
    b64=lambda value:base64.b64encode(value).decode('ascii')
    return f'SCRAM-SHA-256${iterations}:{b64(salt)}${b64(stored)}:{b64(server)}'


def secret_path(directory):return win.state_path(directory,'cluster.dpapi')


def ready_path(directory):return win.state_path(directory,'initialized.json')

def configuration_identity(directory):
    data=Path(directory)/'data'
    return {name:hashlib.sha256(win.state_path(data,name).read_bytes()).hexdigest() for name in ('postgresql.conf','postgresql.auto.conf','pg_hba.conf','pg_ident.conf')}


def ready_identity(directory):
    return {'project':str(NEXT.resolve()),'schema':fingerprint(),'synthetic':True,'postgresql_config':configuration_identity(directory)}



def save_secrets(directory,config):
    packet=_dpapi(MAGIC+json.dumps(config,separators=(',',':')).encode(),True)
    with secret_path(directory).open('xb') as f:f.write(packet);f.flush();os.fsync(f.fileno())


def load_secrets(directory):
    p=secret_path(directory)
    with p.open('rb') as f:raw=f.read(16385)
    if not raw or len(raw)>16384:raise GateError('Protected DEMO cluster marker is invalid')
    plain=_dpapi(raw,False)
    try:
        if not plain.startswith(MAGIC):raise ValueError()
        cfg=json.loads(plain[len(MAGIC):])
        if set(cfg)!={'directory','project','schema','bootstrap_password','demo_password','rate_key','cluster_token'} or cfg['directory']!=str(Path(directory).resolve()) or cfg['project']!=str(NEXT.resolve()) or cfg['schema']!=fingerprint() or not all(isinstance(cfg[k],str) and re.fullmatch('[0-9a-f]{64}',cfg[k]) for k in ('bootstrap_password','demo_password','rate_key','cluster_token')):raise ValueError()
        return cfg
    except (ValueError,TypeError,KeyError):raise GateError('Protected DEMO identity/schema differs; no reset/adoption or migration') from None


class OwnedCluster:
    def __init__(self,directory:Path,admin_password=None):
        self.directory=Path(directory);self.data=self.directory/'data';self.admin_password=admin_password;self.cfg=None;self.proc=None;self.identity=None;self.lock=None
        self.initdb=tool('initdb');self.postgres=tool('postgres');self.pg_ctl=tool('pg_ctl');self.psql_exe=tool('psql')
        # All PostgreSQL executables from the same existing local installed bin.
        if len({Path(x).parent for x in (self.initdb,self.postgres,self.pg_ctl,self.psql_exe)})!=1:raise GateError('PostgreSQL tools must come from the same installation')
        self.base_env={k:v for k,v in os.environ.items() if k.upper() in win.SAFE_OS_ENV}
        self.base_env.update(LC_ALL='C',LANG='C',PGCLIENTENCODING='UTF8')

    def cmd(self,stage,args,*,env=None,payload=None,timeout=60):
        # Command args never contain credential contents. Do not retain raw stdout/stderr.
        try:p=subprocess.run(args,cwd=self.directory,env=env or self.base_env,input=payload,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=timeout,creationflags=subprocess.CREATE_NO_WINDOW)
        except (OSError,subprocess.SubprocessError):raise GateError('Owned DEMO '+stage+' failed') from None
        if p.returncode:raise GateError('Owned DEMO '+stage+' failed (exit '+str(p.returncode)+'); no automatic reset')
        return p.stdout.decode('utf-8','replace').strip()

    def sql(self,text,*,owner=False,database='saures_demo',file=None,atomic=False):
        if not self.proc or self.proc.poll() is not None:raise GateError('Own PostgreSQL is not running')
        self.verify_process()
        env={**self.base_env,'PGPASSWORD':self.cfg['bootstrap_password' if owner else 'demo_password'],'PGCONNECT_TIMEOUT':'5'}
        args=[self.psql_exe,'-X','--no-password','-h',win.HOST,'-p',str(win.DB_PORT),'-U',BOOTSTRAP if owner else 'saures_demo','-d',database,'-v','ON_ERROR_STOP=1','-At','-F','|']
        if file is not None:args+=(['--single-transaction'] if atomic else [])+['-f',str(file)]
        return self.cmd('SQL',args,env=env,payload=text.encode('utf-8') if text is not None else None,timeout=90)

    def verify_process(self):
        if self.proc is None or self.proc.poll() is not None or not self.identity or not win.same_process(self.identity):raise GateError('Own PostgreSQL process identity unavailable')
        pidfile=win.state_path(self.data,'postmaster.pid')
        lines=pidfile.read_text(encoding='utf-8').splitlines()
        if len(lines)<6 or lines[0]!=str(self.proc.pid) or Path(lines[1]).resolve()!=self.data.resolve() or lines[3]!=str(win.DB_PORT) or lines[5]!=win.HOST:raise GateError('Own postmaster marker mismatch')
        if win.listeners(win.DB_PORT)!=[(win.HOST+':'+str(win.DB_PORT),self.proc.pid)]:raise GateError('Unexpected PostgreSQL listener; no service adopted')

    def verify_sql(self,initialized=True):
        ident=self.sql("SELECT current_user,current_setting('data_directory'),inet_server_addr(),inet_server_port(),current_setting('server_version_num');",owner=True,database='postgres').split('|')
        if len(ident)!=5 or ident[0]!=BOOTSTRAP or Path(ident[1]).resolve()!=self.data.resolve() or ident[2:4]!=[win.HOST,str(win.DB_PORT)] or not re.fullmatch('16[0-9]{4}',ident[4]):raise GateError('PostgreSQL SQL identity differs')
        if initialized:
            token=self.cfg['cluster_token']
            if self.sql("SELECT (SELECT value FROM saures_pilot.meta WHERE key='owned-local-demo:"+token+"')='demo';")!='t':raise GateError('Dedicated synthetic DEMO database ownership mismatch')
            win.verify_db(self.cfg['demo_password'],win.clean_env(self.cfg['demo_password']))
            if self.sql("""SELECT to_regclass('saures_pilot.pilot_client_timeline_comments') IS NOT NULL AND
                EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid=to_regclass('saures_pilot.pilot_client_timeline_comments') AND tgfoid=to_regprocedure('saures_pilot.r31_timeline_comment_immutable()') AND tgname='pilot_client_timeline_comments_immutable' AND tgtype=27 AND tgenabled IN ('O','A')) AND
                EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid=to_regclass('saures_pilot.pilot_client_timeline_comments') AND tgfoid=to_regprocedure('saures_pilot.r31_timeline_comment_immutable()') AND tgname='pilot_client_timeline_comments_no_truncate' AND tgtype=34 AND tgenabled IN ('O','A'));""")!='t':
                raise GateError('Owned DEMO comment timeline schema or immutable triggers missing; no automatic migration')

    def initialize(self):
        win.validate_initial_password(self.admin_password)
        self.cfg={'directory':str(self.directory.resolve()),'project':str(NEXT.resolve()),'schema':fingerprint(),**{k:secrets.token_hex(32) for k in ('bootstrap_password','demo_password','rate_key','cluster_token')}}
        save_secrets(self.directory,self.cfg)
        # Windows initdb's console password prompt cannot reliably read redirected stdin.
        # Provide a SCRAM verifier (not the generated plaintext password) via an exclusive
        # short-lived sensitive file. PostgreSQL accepts a precomputed SCRAM verifier.
        path=win.state_path(self.directory,'bootstrap-verifier-'+secrets.token_hex(16)+'.tmp')
        created=False
        try:
            with path.open('xb') as f:
                created=True
                f.write(scram_verifier(self.cfg['bootstrap_password']).encode('ascii')+b'\n');f.flush();os.fsync(f.fileno())
            self.cmd('initdb',[self.initdb,'-D',str(self.data),'--encoding=UTF8','--locale=C','--username='+BOOTSTRAP,'--auth=scram-sha-256','--pwfile='+str(path),'--data-checksums'],timeout=120)
        finally:
            if created:path.unlink(missing_ok=True)

    def start_postgres(self):
        if (self.data/'postmaster.pid').exists():raise GateError('Existing postmaster marker; no ownership adoption or automatic recovery')
        win.state_path(self.data,'PG_VERSION')
        if (self.data/'PG_VERSION').read_text(encoding='ascii').strip()!='16':raise GateError('Owned DEMO PostgreSQL version differs')
        # Use fixed command-line loopback settings, no inherited PG_*.
        exclusive_port(win.DB_PORT)
        self.proc=subprocess.Popen([self.postgres,'-D',str(self.data),'-c','listen_addresses=127.0.0.1','-c','port=55432','-c','unix_socket_directories=','-c','max_connections=30','-c','shared_buffers=32MB','-c','log_statement=none','-c','log_min_error_statement=panic'],cwd=self.directory,env=self.base_env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
        self.identity=win.process_identity(self.proc.pid)
        if not self.identity or Path(self.identity['exe']).resolve()!=Path(self.postgres).resolve():raise GateError('Own postmaster executable identity mismatch')
        until=time.monotonic()+35
        while time.monotonic()<until:
            if self.proc.poll() is not None:raise GateError('Own PostgreSQL exited before readiness')
            if (self.data/'postmaster.pid').is_file():
                lines=(self.data/'postmaster.pid').read_text(encoding='utf-8').splitlines()
                if len(lines)>=8 and lines[7].strip()=='ready':
                    self.verify_process();win.atomic_marker(self.directory,'postgres-owner.json',{**self.identity,'project':str(NEXT.resolve())});return
            time.sleep(.25)
        raise GateError('Own PostgreSQL readiness timeout')

    def atomic_schema_import(self):
        raw=(NEXT/'migration/schema.sql').read_bytes()
        if hashlib.sha256(raw).hexdigest()!=BARE_SCHEMA_SHA256:raise GateError('Bare schema SQL differs from approved release')
        update=update_019_bytes()
        token=self.cfg['cluster_token']
        if not isinstance(token,str) or not re.fullmatch('[a-f0-9]{64}',token):raise GateError('Invalid owned DEMO schema identity')
        content=raw.decode('utf-8')
        if any(re.match(r'^\s*(BEGIN|START TRANSACTION|COMMIT|ROLLBACK)\b',line,re.I) for line in content.splitlines() if not line.lstrip().startswith('--')):
            raise GateError('Unexpected bare schema transaction command')
        schema_path=win.state_path(self.directory,'bootstrap-schema-'+secrets.token_hex(16)+'.sql')
        update_path=win.state_path(self.directory,'bootstrap-update019-'+secrets.token_hex(16)+'.sql')
        bundle=win.state_path(self.directory,'bootstrap-import-'+secrets.token_hex(16)+'.sql')
        created=False;update_created=False;assembled=False
        try:
            with schema_path.open('x',encoding='utf-8',newline='\n') as f:
                created=True
                f.write("BEGIN;\n"+content+"\nINSERT INTO saures_pilot.meta(key,value) VALUES ('mode','demo'),('owned-local-demo:"+token+"','demo');\nSET LOCAL saures.local_demo_schema_token='"+token+"';\nCOMMIT;\n")
            with update_path.open('xb') as f:
                update_created=True;f.write(update)
            prepare_atomic_import(bundle,NEXT/'migration'/SCRIPT_NAMES[0],schema_path,*(NEXT/'migration'/n for n in SCRIPT_NAMES[2:-1]),update_path)
            assembled=True
            self.sql(None,file=bundle,atomic=True)
        finally:
            if assembled:bundle.unlink(missing_ok=True)
            if update_created:update_path.unlink(missing_ok=True)
            if created:schema_path.unlink(missing_ok=True)

    def bootstrap(self):
        self.verify_sql(False)
        self.sql("CREATE ROLE saures_demo LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD '"+self.cfg['demo_password']+"';\nCREATE DATABASE saures_demo OWNER saures_demo;",owner=True,database='postgres')
        # The strict existing combiner receives known explicitly wrapped scripts;
        # the only bare release schema is wrapped exactly once, all SQL in one transaction.
        self.atomic_schema_import()
        self.verify_sql()
        # Owner selects initial admin password, never uses QA credentials. Bootstrap existing API credential policy.
        self.sql("INSERT INTO saures_pilot.users(id,name,role,active) VALUES(1,'DEMO local administrator','admin',1);")
        env=win.clean_env(self.cfg['demo_password'],self.cfg['rate_key']);env['PILOT_USER_PASSWORD']=self.admin_password
        self.cmd('admin bootstrap',[tool('node'),str(NEXT/'dist/api/apps/api/src/bootstrap.js'),'1','admin'],env=env,timeout=30)
        self.admin_password=None
        # Fresh confirmed owned DEMO only. Existing initialized clusters take the
        # verify_sql branch and never execute seed again (even if now empty).
        self.verify_sql()
        self.sql(business_seed_sql(self.cfg['cluster_token']))
        self.sql(None,file=NEXT/'migration/verify_integrations.sql') # physical schema checks, no secrets/logs
        win.atomic_marker(self.directory,'initialized.json',ready_identity(self.directory))

    def __enter__(self):
        if os.name!='nt':raise GateError('Managed local DEMO requires Windows')
        import msvcrt
        # Root directory MUST be an absolute unredirected path. Fresh creates under the launch state.
        secret=win.state_path(self.directory,'cluster.dpapi')
        if not secret.exists():win.validate_initial_password(self.admin_password)
        self.directory.mkdir(parents=True,exist_ok=True)
        self.lock=win.state_path(self.directory,'cluster.lock').open('a+b')
        try:
            if self.lock.seek(0,os.SEEK_END)==0:self.lock.write(b'0');self.lock.flush()
            self.lock.seek(0)
            try:msvcrt.locking(self.lock.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:raise GateError('An owned synthetic cluster owner is already active') from None
            exclusive_port(win.PORT);exclusive_port(win.DB_PORT)
            win.command('start') # build availability before database creation
            new=not secret_path(self.directory).exists()
            if new:
                if set(x.name for x in self.directory.iterdir())!={'cluster.lock'}:raise GateError('Owned DEMO directory is nonempty or partially initialized; no reset')
                self.initialize()
            else:
                if not ready_path(self.directory).is_file() or json.loads(ready_path(self.directory).read_text(encoding='utf-8'))!=ready_identity(self.directory):raise GateError('Owned DEMO initialization incomplete or incompatible; no reset/adoption')
                self.cfg=load_secrets(self.directory)
                if self.admin_password is not None:raise GateError('Existing DEMO password cannot be reset by launcher')
            self.start_postgres()
            if new:self.bootstrap()
            else:self.verify_sql()
            return self
        except BaseException:self.close();raise
        finally:self.admin_password=None

    def close(self):
        try:
            if self.proc is not None and self.proc.poll() is None:
                # The only signal via pg_ctl is to the exact original own PID+exe+data+listener.
                try:
                    self.verify_process()
                    self.cmd('PostgreSQL stop',[self.pg_ctl,'-D',str(self.data),'-w','-t','30','stop','-m','fast'],timeout=45)
                    self.proc.wait(timeout=10)
                except (GateError,OSError,subprocess.SubprocessError):
                    # Only own direct Popen handle, never kill by PID or adopt a foreign cluster.
                    if self.proc.poll() is None:self.proc.terminate();self.proc.wait(timeout=10)
                    raise GateError('Owned PostgreSQL graceful stop failed; inspect before restart') from None
            if self.proc is not None:
                if (self.data/'postmaster.pid').exists():raise GateError('Own PostgreSQL did not stop gracefully; no automatic recovery')
                exclusive_port(win.DB_PORT)
                marker=win.state_path(self.directory,'postgres-owner.json')
                if marker.is_file() and json.loads(marker.read_text(encoding='utf-8'))=={**self.identity,'project':str(NEXT.resolve())}:marker.unlink()
        finally:
            if self.lock is not None:self.lock.close();self.lock=None

    def __exit__(self,*_):self.close()


class ManagedDemo:
    """One foreground owner; stop API before its exact PostgreSQL child."""
    def __init__(self,directory,admin_password=None,use_saved_key=True):
        self.directory=Path(directory);self.cluster=OwnedCluster(self.directory/'owned-db',admin_password);self.api=None;self.use_saved_key=use_saved_key
    def __enter__(self):
        self.cluster.__enter__()
        try:
            self.api=win.ManagedPilot(self.cluster.cfg['demo_password'],self.directory,self.use_saved_key,rate_key=self.cluster.cfg['rate_key'])
            self.api.__enter__();return self
        except BaseException:self.cluster.close();raise
    def __exit__(self,*_):
        try:
            if self.api is not None:self.api.close()
        finally:self.cluster.close()
