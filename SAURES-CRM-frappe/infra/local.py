"""Guarded local Docker Desktop synthetic Frappe CRM lifecycle. No remote context."""
from __future__ import annotations
import argparse, getpass, hashlib, io, ipaddress, json, os, re, secrets, shutil, socket, stat, subprocess, sys, tempfile, warnings
from contextlib import contextmanager
from pathlib import Path

INFRA=Path(__file__).resolve().parent; APP=INFRA.parent/'app'/'saures_crm'; STATE=INFRA/'.runtime'; LOCK=STATE/'images.json'
OWNER=STATE/'owner.json'; BACKUPS=INFRA/'backups'; PORT=18800
TAGS={'crm':'ghcr.io/frappe/crm:v16.10.0','db':'mariadb:11.8','redis':'redis:7.2-alpine'}
FILES=('framework_json.py','runtime.py','js-patches.lock','runtime-patches.lock','os-patches.lock','xml-patches.lock','util-patches.lock','expat-patches.lock','x11-patches.lock','debian-libs.lock','decoder.lock','renderer.lock','messenger.lock','media.lock','media.Dockerfile','Dockerfile','frontend.patch','ops.py','verify_upstream.py','crm-release-tree.json','compose.yaml','local.py','vendor/flit_core-3.12.0-py3-none-any.whl')
LABEL='com.saures.frappetest.owner'; MAX_PAYLOAD=129*1024*1024; MAGIC=b'SAURES-FRAPPE-BACKUP\x01'
class Blocked(RuntimeError):pass
QUALIFICATION = 'saures-qualification.localhost'
def refuse(message):raise Blocked(message)
def checked(path):
    path=Path(path).absolute()
    if '..' in path.parts or not path.is_relative_to(INFRA):refuse('path outside dedicated infra')
    for p in (path,*path.parents):
        try:s=p.lstat()
        except FileNotFoundError:continue
        if stat.S_ISLNK(s.st_mode) or getattr(s,'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',0x400):refuse('redirected path refused')
    return path
def save_new(path,value):
    path=checked(path)
    with path.open('xb') as f:f.write(json.dumps(value,indent=2).encode());f.flush();os.fsync(f.fileno())
def read_json(path):return json.loads(checked(path).read_text(encoding='utf-8'))
def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def confirm(prompt,want):
    if not sys.stdin.isatty() or not sys.stdout.isatty():refuse('interactive console required')
    if input(prompt).strip()!=want:refuse('not confirmed')
def secret(prompt,minlen=16,maxlen=128,repeat=True):
    if not sys.stdin.isatty() or not sys.stdout.isatty():refuse('interactive console required; no secrets on command line')
    with warnings.catch_warnings():
        warnings.simplefilter('error',getpass.GetPassWarning)
        try:value=getpass.getpass(prompt)
        except getpass.GetPassWarning:refuse('secure terminal password entry unavailable')
    if not minlen<=len(value)<=maxlen or any(c in value for c in '\x00\r\n'):refuse('invalid secret length')
    if repeat:
        with warnings.catch_warnings():
            warnings.simplefilter('error',getpass.GetPassWarning)
            try:again=getpass.getpass('Repeat: ')
            except getpass.GetPassWarning:refuse('secure terminal password entry unavailable')
        if value!=again:refuse('secrets differ')
    return value
def safe_env():
    return {k:v for k,v in os.environ.items() if not k.upper().startswith(('COMPOSE_','SAURES_','DOCKER_HOST','DOCKER_CONTEXT','DOCKER_TLS','DOCKER_CERT'))}
def run(args,*,env=None,payload=None,timeout=120,raw=False):
    try:p=subprocess.run(args,cwd=INFRA,env=env or safe_env(),input=payload,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout)
    except (OSError,subprocess.SubprocessError):refuse('command failed or timed out: '+args[0])
    if p.returncode:refuse('command blocked (exit '+str(p.returncode)+'): '+args[0]+'; inspect local engine/runtime prerequisites')
    return p.stdout if raw else p.stdout.decode('utf-8','strict').strip()
def port_free(port=PORT):
    try:
        with socket.socket() as s:
            if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):s.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            s.bind(('127.0.0.1',port))
    except OSError:refuse(f'loopback port {port} occupied; no existing process touched')
class Docker:
    def __init__(self):
        if os.name!='nt' and sys.platform!='darwin':refuse('Windows or macOS Docker Desktop required')
        if any(os.environ.get(k) for k in ('DOCKER_HOST','DOCKER_CONTEXT','DOCKER_TLS_VERIFY','DOCKER_CERT_PATH')):refuse('explicit Docker remote/context overrides refused')
        exe=shutil.which('docker')
        if not exe:refuse('Docker CLI unavailable')
        self.exe=exe;self.context=run([exe,'context','show'])
        meta=json.loads(run([exe,'context','inspect',self.context]))
        if len(meta)!=1:refuse('invalid Docker context')
        host=meta[0].get('Endpoints',{}).get('docker',{}).get('Host')
        if os.name=='nt':
            if host not in ('npipe:////./pipe/docker_engine','npipe:////./pipe/dockerDesktopLinuxEngine'):
                refuse('only local Windows Docker Desktop named pipe allowed')
        else:
            expected=Path.home()/'.docker'/'run'/'docker.sock'
            if self.context!='desktop-linux' or host!='unix://'+str(expected) or not expected.is_socket() or expected.is_symlink():
                refuse('only local macOS Docker Desktop socket allowed')
        try:ostype=self.call('info','--format','{{.OSType}}')
        except Blocked:refuse('Docker Engine is unavailable; start Docker Desktop manually and verify docker version (no services changed)')
        if ostype!='linux':refuse('local Linux Docker Engine required (start Docker Desktop manually)')
        self.call('compose','version')
    def call(self,*args,**kw):return run([self.exe,'--context',self.context,*args],**kw)
    def inspect(self,kind,name):return json.loads(self.call(kind,'inspect',name))[0]
    def image(self,name):return self.inspect('image',name)
    def resource_list(self,kind,project):
        args={'container':('ps','-a'),'volume':('volume','ls'),'network':('network','ls')}[kind]
        fmt='{{.ID}}' if kind in ('container','network') else '{{.Name}}'
        values=self.call(*args,'--filter','label=com.docker.compose.project='+project,'--format',fmt).splitlines()
        return [self.inspect(kind,x) for x in values if x]
    def ownership(self,record,*,fresh=False):
        project=record['project'];token=record['token']
        if not re.fullmatch('saures-frappe-[a-f0-9]{12}',project) or not re.fullmatch('[a-f0-9]{64}',token):refuse('invalid local owner marker')
        try:
            subnet=ipaddress.ip_network(record.get('subnet',''),strict=True)
            ingress=ipaddress.ip_network(record.get('ingress_subnet',''),strict=True)
        except (ValueError,TypeError):refuse('invalid isolated subnet')
        pool=ipaddress.ip_network('172.16.0.0/16')
        if any(net.prefixlen!=24 or not net.subnet_of(pool) for net in (subnet,ingress)) or subnet.overlaps(ingress):refuse('invalid isolated subnet')
        result={kind:self.resource_list(kind,project) for kind in ('container','volume','network')}
        if fresh and any(result.values()):refuse('project resources already exist; no adoption')
        for kind,items in result.items():
            for item in items:
                labels=item.get('Config',{}).get('Labels',{}) if kind=='container' else item.get('Labels',{})
                if labels.get(LABEL)!=token or labels.get('com.docker.compose.project')!=project:refuse('foreign resource; no operation')
                if kind=='network':
                    configured=item.get('IPAM',{}).get('Config',[]) or []
                    role=labels.get('com.docker.compose.network')
                    expected={'local':subnet,'ingress':ingress}.get(role)
                    if expected is None or len(configured)!=1 or configured[0].get('Subnet')!=str(expected) or bool(item.get('Internal'))!=(role=='local'):
                        refuse('owned network configuration differs')
        # Also refuse name collisions without Compose labels. These names are
        # generated by this exact fixed compose project, never foreign targets.
        # A name filter also finds stopped containers without Compose labels.
        # Keep the exact prefix check below because Docker matches substrings.
        for kind,args in [('container',('ps','-a','--filter','name='+project,'--format','{{.Names}}')),('volume',('volume','ls','--format','{{.Name}}')),('network',('network','ls','--format','{{.Name}}'))]:
            found={x.get('Name','').removeprefix('/') for x in result[kind]}
            for n in self.call(*args).splitlines():
                if n.startswith((project+'-',project+'_')) and n not in found:refuse('foreign name collision; no operation')
        return result
    def compose(self,record,lock,*args,**kw):
        self.ownership(record)
        env=safe_env();env.update(SAURES_OWNER=record['token'],SAURES_SUBNET=record['subnet'],SAURES_INGRESS_SUBNET=record['ingress_subnet'],SAURES_APP_IMAGE=lock['app_tag'],SAURES_DB_IMAGE=lock['images']['db'],SAURES_REDIS_IMAGE=lock['images']['redis'])
        if record['kind']=='qualification':
            env.update(SAURES_SITE=QUALIFICATION, SAURES_PORT='18810')
        return self.call('compose','--project-directory',str(INFRA),'--env-file',str(INFRA/'empty.env'),'-f',str(INFRA/'compose.yaml'),'-p',record['project'],*args,env=env,**kw)
def input_files():
    if not (APP/'pyproject.toml').is_file():refuse('app/saures_crm/pyproject.toml missing; await extension source')
    if APP.resolve()!=APP or not APP.resolve().is_relative_to(INFRA.parent.resolve()):refuse('redirected extension root')
    paths={f'infra/{n}':INFRA/n for n in FILES};paths['infra/empty.env']=INFRA/'empty.env'
    for line in (line for group in ('messenger','decoder','renderer')
                 for line in (INFRA/(group+'.lock')).read_text().splitlines()):
        package,checksum=line.split()
        name,version=package.split('==')
        tag='cp314-cp314-manylinux_2_28_x86_64' if name=='plutoprint' else 'py3-none-any'
        wheel=f"{name.replace('-', '_')}-{version}-{tag}.whl"
        path=checked(INFRA/'.runtime'/'sdk'/wheel)
        if not path.is_file() or checksum!='--hash=sha256:'+digest(path):
            refuse('Missing or invalid SDK wheel: '+wheel)
        paths['infra/vendor/'+wheel]=path
    for line in (INFRA/'media.lock').read_text().splitlines():
        checksum, name = line.split()
        path = checked(INFRA/'.runtime'/'media'/'runtime'/name)
        if not path.is_file() or digest(path) != checksum:
            refuse('Missing or invalid media artifact: '+name)
        paths['infra/media/'+name] = path
    for group, suffix in (('os-patches', '.deb'), ('xml-patches', '.deb'), ('util-patches', '.deb'), ('expat-patches', '.deb'), ('x11-patches', '.deb'), ('debian-libs', '.deb'), ('js-patches', '.tgz'), ('runtime-patches', '.tgz')):
        entries = checked(INFRA/(group + '.lock')).read_text().splitlines()
        if not entries:refuse('Empty patch lock')
        for line in entries:
            checksum, name = line.split()
            key = f'infra/{group}/{name}'
            if (not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._%+~-]+', name)
                    or not name.endswith(suffix) or key in paths):
                refuse('Invalid patch entry')
            path = checked(STATE/group/name)
            if not path.is_file() or checksum != digest(path):
                refuse('Missing or invalid security patch: ' + name)
            paths[key] = path
    for p in APP.rglob('*'):
        if any(x in ('.git','__pycache__') for x in p.parts) or p.suffix=='.pyc':continue
        if p.is_symlink() or getattr(p.lstat(),'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',0x400):refuse('redirected extension source')
        if p.is_file():paths['app/'+p.relative_to(APP).as_posix()]=p
    return paths
def source_hash():return hashlib.sha256(json.dumps({k:digest(v) for k,v in sorted(input_files().items())},sort_keys=True).encode()).hexdigest()
def load_lock(d):
    lock=read_json(LOCK)
    if lock['source_hash']!=source_hash() or lock['versions']['crm']!='16.10.0':refuse('image lock not for exact current source; do not rebuild an existing contour')
    for key,repo in [('crm','ghcr.io/frappe/crm'),('db','mariadb'),('redis','redis')]:
        if not re.fullmatch(r'(?:docker.io/library/)?'+re.escape(repo)+r'@sha256:[a-f0-9]{64}',lock['images'][key]):refuse('unlocked official image')
        d.image(lock['images'][key])
    if d.image(lock['app_tag'])['Id']!=lock['app_id']:refuse('local extension image changed')
    return lock
def prepare(d):
    if LOCK.exists() or OWNER.exists():refuse('existing lock/contour; no replacement')
    confirm('Fetch official Docker images and build isolated local extension? Type FETCH: ','FETCH')
    paths=input_files();shash=source_hash();images={}
    for key,tag in TAGS.items():
        d.call('pull','--platform','linux/amd64',tag,timeout=1800)
        repo=tag.rsplit(':',1)[0];found=[x for x in d.image(tag).get('RepoDigests',[]) if re.fullmatch(r'(?:docker.io/library/)?'+re.escape(repo)+r'@sha256:[a-f0-9]{64}',x)]
        if len(found)!=1:refuse('no unique official image digest: '+key)
        images[key]=found[0]
    image=f'saures-frappe-extension:{shash[:16]}'
    with tempfile.TemporaryDirectory(prefix='build-',dir=STATE) as folder:
        folder=checked(Path(folder))
        for name,path in paths.items():
            dest=folder/(name.removeprefix('infra/') if name.startswith('infra/') else 'saures_crm/'+name.removeprefix('app/'));dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(path,dest)
        if source_hash()!=shash:refuse('extension source changed during staging')
        d.call('build','--network','none','--pull=false','--platform','linux/amd64','--build-arg','CRM_BASE='+images['crm'],'-t',image,str(folder),timeout=1200)
    versions=json.loads(d.call('run','--rm','--network','none','--entrypoint','/home/frappe/frappe-bench/env/bin/python',image,'/opt/saures/verify_upstream.py'))
    if versions['crm']!='16.10.0' or not versions['frappe'].startswith('16.') or not versions['python'].startswith('3.14.') or versions['verified_files']!=1264:refuse('exact dependency verification failed')
    save_new(LOCK,{'images':images,'versions':versions,'app_tag':image,'app_id':d.image(image)['Id'],'source_hash':shash})
def new_record(d,lock,path,kind):
    occupied=[]
    for name in d.call('network','ls','--format','{{.ID}}').splitlines():
        for config in d.inspect('network',name).get('IPAM',{}).get('Config',[]) or []:
            if config.get('Subnet'):occupied.append(ipaddress.ip_network(config['Subnet'],strict=False))
    def host_route_free(net):
        if sys.platform!='darwin':return True
        route=run(['/sbin/route','-n','get',str(net.network_address+1)])
        return bool(re.search(r'^destination:\s+default$',route,re.MULTILINE))
    available=[str(net) for net in ipaddress.ip_network('172.16.0.0/16').subnets(new_prefix=24)
               if all(not net.overlaps(used) for used in occupied) and host_route_free(net)]
    if len(available)<2:refuse('no free isolated subnet pair; no existing network changed')
    record={'project':'saures-frappe-'+secrets.token_hex(6),'token':secrets.token_hex(32),'subnet':available[0],
            'ingress_subnet':available[1],'kind':kind,'stage':'provisioning','image_id':lock['app_id']}
    d.ownership(record,fresh=True);save_new(path,record);return record
def mark_ready(path,record):
    path=checked(path);tmp=path.with_name(path.name+'.'+secrets.token_hex(8)+'.tmp');record['stage']='ready';save_new(tmp,record);os.replace(tmp,path)
def get_owner(d,lock):
    record=read_json(OWNER)
    if record.get('kind') not in ('owner','qualification') or record.get('image_id')!=lock['app_id']:refuse('different ownership/image; no adoption')
    d.ownership(record);return record
def ops(d,r,l,action,payload=None,raw=False):
    return d.compose(r,l,'run','--rm','-T','--no-deps','ops',action,payload=payload,raw=raw,timeout=600)
def db_start(d,r,l):d.compose(r,l,'up','-d','--no-build','--pull','never','--no-recreate','--wait','--wait-timeout','120','db','redis-cache','redis-queue',timeout=180)
def stop(d,r,l=None):
    # Exact container IDs from verified owned project labels; no compose file
    # or image mutation, and stop still works if app source has since changed.
    # B01 runs RQ. Stop producers before the worker, leaving Redis and SQL
    # available until the worker has finished shutting down.
    b01 = r.get("kind") == "b01"
    producers = {"frontend", "backend", "websocket", "reminders"}
    if b01:
        producers.add("scheduler")
    phases = (producers, {"worker"}, None) if b01 else (producers, None)
    for phase in phases:
        items=d.ownership(r)['container'];ids=[]
        for item in items:
            service=item.get('Config',{}).get('Labels',{}).get('com.docker.compose.service')
            selected = service in phase if phase is not None else (b01 or service not in producers)
            if selected and item.get('State',{}).get('Running'):
                ident=item.get('Id','')
                if not re.fullmatch('[a-f0-9]{64}',ident):refuse('invalid container identity')
                ids.append(ident)
        if ids:
            d.call('container','stop','-t','180' if b01 else '30',*ids,timeout=240 if b01 else 120)
def stopped(d,r):
    if any(x.get('State',{}).get('Running') for x in d.ownership(r)['container']):refuse('stop this isolated contour first')
def bootstrap_db(d,r,l):
    d.compose(r,l,'run','--rm','-T','--no-deps','secret-init',payload=secrets.token_hex(32).encode());db_start(d,r,l)
def install(d,l,qualification=False):
    if OWNER.exists():refuse('existing or partial contour; no automatic reset')
    port_free(18810 if qualification else PORT)
    confirm('New isolated site, no real data. Type INSTALL: ','INSTALL')
    admin=secret('Choose new Administrator password (16-128 characters): ')
    r=new_record(d,l,OWNER,'qualification' if qualification else 'owner')
    try:bootstrap_db(d,r,l);ops(d,r,l,'init',admin.encode());mark_ready(OWNER,r)
    finally:admin=None;stop(d,r,l)
    print('Initialized owned site; use start to open it.')
def start(d,r,l):
    if r['stage']!='ready':refuse('incomplete contour; no automatic reset')
    qualification = r['kind']=='qualification'
    port = 18810 if qualification else PORT
    stopped(d,r);port_free(port)
    try:
        db_start(d,r,l);ops(d,r,l,'verify')
        services = ['backend','websocket','frontend']
        if not qualification:services.append('reminders')
        d.compose(r,l,'up','-d','--pull','never','--no-build','--no-recreate',*services)
        result=d.ownership(r);front=[x for x in result['container'] if x.get('Config',{}).get('Labels',{}).get('com.docker.compose.service')=='frontend']
        if len(front)!=1 or front[0].get('HostConfig',{}).get('PortBindings',{}).get('8080/tcp')!=[{'HostIp':'127.0.0.1','HostPort':str(port)}]:refuse('unexpected port binding; stop owned services')
        expected={'backend','websocket','frontend','reminders','db','redis-cache','redis-queue'}
        if qualification:expected.remove('reminders')
        services={item['Config']['Labels']['com.docker.compose.service'] for item in result['container']}
        if services!=expected or len(result['container'])!=len(expected):refuse('unexpected service inventory')
        ingress_name=r['project']+'_ingress'
        for item in result['container']:
            service=item.get('Config',{}).get('Labels',{}).get('com.docker.compose.service')
            if service in ('websocket','reminders') and item['HostConfig'].get('Init') is not True:
                refuse('Service requires Docker init')
            if service in ('backend','websocket','frontend','reminders') and item['Image']!=l['app_id']:
                refuse('unexpected application image')
            networks=set(item.get('NetworkSettings',{}).get('Networks',{}))
            if service=='reminders' and (networks!={r['project']+'_local'} or item['HostConfig'].get('PortBindings')
                    or not item['State']['Running'] or item['Config']['Cmd']!=['reminders']
                    or item['Config']['Entrypoint']!=['/home/frappe/frappe-bench/env/bin/python','/opt/saures/ops.py']):
                refuse('unexpected reminder service configuration')
            if (ingress_name in networks)!=(service=='frontend'):refuse('unexpected ingress network membership')
    except BaseException:stop(d,r,l);raise
    print(f'Local containers started, application readiness still requires browser check: http://127.0.0.1:{port}/')
def archive_path(name):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,70}\.sfrappe',name):refuse('archive basename must end .sfrappe')
    return checked(BACKUPS/name)
def key(phrase,salt):return hashlib.pbkdf2_hmac('sha256',phrase.encode(),salt,600_000,32)
def seal(payload,phrase,l):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not 0<len(payload)<=MAX_PAYLOAD:refuse('empty/oversized backup')
    salt=secrets.token_bytes(16);nonce=secrets.token_bytes(12);revision=hashlib.sha256(json.dumps(l,sort_keys=True).encode()).digest()
    head=MAGIC+revision+salt+nonce;return head+AESGCM(key(phrase,salt)).encrypt(nonce,payload,head)
def unseal(blob,phrase,l):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.exceptions import InvalidTag
    i=len(MAGIC);head=blob[:i+60]
    if not i+76<len(blob)<=i+76+MAX_PAYLOAD or not blob.startswith(MAGIC):refuse('archive format/version differs')
    revisions=[l]
    # The WebSocket init migration changes only host files. Accept the exact
    # previous lock for the same image, retaining all other lock fields.
    previous='057d240e5835bbff73dec9ce53e7a4b0a65c28302c303162e8b635833cf08d26'
    if l['app_tag']=='saures-frappe-extension:'+previous[:16]:
        revisions.append(dict(l,source_hash=previous))
    if not any(head[i:i+32]==hashlib.sha256(json.dumps(lock,sort_keys=True).encode()).digest() for lock in revisions):
        refuse('archive format/version differs')
    try:return AESGCM(key(phrase,head[i+32:i+48])).decrypt(head[-12:],blob[len(head):],head)
    except InvalidTag:refuse('wrong passphrase or tampered archive')
def backup(d,r,l,name):
    if r['kind']=='qualification':refuse('qualification backup is not enabled')
    if r['stage']!='ready':refuse('site not initialized')
    path=archive_path(name)
    if path.exists():refuse('archive exists; no overwrite')
    stopped(d,r);phrase=secret('New encrypted archive passphrase (16+ characters): ')
    try:
        db_start(d,r,l);data=ops(d,r,l,'backup',raw=True);encrypted=seal(data,phrase,l)
        BACKUPS.mkdir(exist_ok=True)
        with path.open('xb') as f:f.write(encrypted);f.flush();os.fsync(f.fileno())
        print('Encrypted archive created; verify before relying on it.')
    finally:stop(d,r,l)
def read_archive(l,name):
    path=archive_path(name);phrase=secret('Archive passphrase: ',repeat=False)
    with path.open('rb') as f:raw=f.read(MAX_PAYLOAD+len(MAGIC)+77)
    return unseal(raw,phrase,l)
def restore(d,l,name):
    # Authenticated decrypt and explicit confirmation BEFORE any destination
    # resources; source is never used. Target has a unique unexposed project.
    data=read_archive(l,name);confirm('Restore into NEW unexposed rehearsal only. Type RESTORE-NEW: ','RESTORE-NEW')
    directory=checked(STATE/'rehearsals'/secrets.token_hex(10));directory.mkdir(parents=True,exist_ok=False)
    path=directory/'owner.json';r=new_record(d,l,path,'rehearsal')
    try:bootstrap_db(d,r,l);ops(d,r,l,'restore',data);mark_ready(path,r)
    finally:stop(d,r,l)
    print('Rehearsal restored and stopped; no web frontend was created. Original untouched.')
@contextmanager
def operation_lock():
    checked(STATE).mkdir(exist_ok=True)
    with checked(STATE/'operation.lock').open('a+b') as f:
        if not f.seek(0,os.SEEK_END):f.write(b'0');f.flush()
        f.seek(0)
        if os.name=='nt':
            import msvcrt
            try:msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:refuse('another local operation is active')
        else:
            import fcntl
            try:fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError:refuse('another local operation is active')
        try:yield
        finally:
            if os.name=='nt':f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(f.fileno(),fcntl.LOCK_UN)
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=['preflight','prepare-images','install','install-qualification','start','stop','status','backup','verify-backup','restore-rehearsal']);p.add_argument('archive',nargs='?');a=p.parse_args()
    try:
        d=Docker()
        if a.action=='preflight':port_free();print('Local Linux Engine/Compose and port reachable; images/site not yet qualified.');return 0
        with operation_lock():
            if a.action=='prepare-images':prepare(d);return 0
            if a.action in ('stop','status'):
                r=read_json(OWNER)
                if r.get('kind') not in ('owner','qualification'):refuse('no initialized local owner marker')
                d.ownership(r)
                if a.action=='stop':stop(d,r);print('Owned services stopped; volumes retained.')
                else:print(json.dumps({'stage':r['stage'],'running':sum(bool(x.get('State',{}).get('Running')) for x in d.ownership(r)['container'])}))
                return 0
            l=load_lock(d)
            if a.action in ('install','install-qualification'):install(d,l,a.action=='install-qualification');return 0
            if a.action in ('verify-backup','restore-rehearsal'):
                if OWNER.exists() and read_json(OWNER)['kind']=='qualification':refuse('qualification restore is not enabled')
                if not a.archive:refuse('archive basename required')
                if a.action=='verify-backup':read_archive(l,a.archive);print('Authenticated archive matches image lock; no restore performed.')
                else:restore(d,l,a.archive)
                return 0
            r=get_owner(d,l)
            if a.action=='start':start(d,r,l)
            elif a.action=='stop':stop(d,r,l);print('Owned services stopped; volumes retained.')
            elif a.action=='status':print(json.dumps({'stage':r['stage'],'running':sum(bool(x.get('State',{}).get('Running')) for x in d.ownership(r)['container'])}))
            elif a.action=='backup':
                if not a.archive:refuse('archive basename required')
                backup(d,r,l,a.archive)
        return 0
    except (Blocked,OSError,ValueError,KeyError,ImportError) as e:
        print('BLOCKED: '+(str(e) if isinstance(e,Blocked) else type(e).__name__),file=sys.stderr);return 1
    except KeyboardInterrupt:return 130
if __name__=='__main__':raise SystemExit(main())
