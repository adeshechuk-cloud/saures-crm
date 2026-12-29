"""Container-only operations; invoked by guarded local.py, never public endpoints."""
from __future__ import annotations
import contextlib, io, json, os, re, secrets, subprocess, sys, tarfile, tempfile
from pathlib import Path, PurePosixPath

BENCH=Path('/home/frappe/frappe-bench'); SITES=BENCH/'sites'; SITE=os.environ.get('SAURES_SITE', 'saures-test.localhost')
if SITE not in ('saures-test.localhost','saures-qualification.localhost'):
    raise RuntimeError('invalid site profile')
SECRET=Path('/run/saures-secret'); SITE_DIR=SITES/SITE
LIMIT=128*1024*1024
NAMES=('site_config.json','database.sql.gz','public.tgz','private.tgz')
SAFETY={'mute_emails':1,'disable_telemetry':1,'pause_scheduler':1,'disable_scheduler':1,
        'saures_messenger_network':0,'saures_messenger_scheduler':0,
        'server_script_enabled':0,'developer_mode':0,'saures_catalog_test_mode':1}

if SITE == 'saures-qualification.localhost':
    SAFETY.update(saures_catalog_test_mode=0, saures_qualification=1, saures_telephony_network=0)

def fail(message):raise RuntimeError(message)
def owner():
    value=os.environ.get('SAURES_OWNER','')
    if not re.fullmatch('[a-f0-9]{64}',value):fail('invalid isolated owner')
    return value
def write_new(path,data,mode=0o600):
    with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,mode),'wb') as f:f.write(data)
def write_json(path,value):
    tmp=path.with_name(path.name+'.'+secrets.token_hex(8)+'.tmp');write_new(tmp,json.dumps(value,indent=2).encode());os.replace(tmp,path)
def dbroot():
    if (SECRET/'owner').read_text()!=owner():fail('database secret owner differs')
    value=(SECRET/'db-root').read_text()
    if not re.fullmatch('[a-f0-9]{64}',value):fail('invalid isolated DB secret')
    return value
def secret_init():
    if any(SECRET.iterdir()):fail('secret volume is not fresh')
    value=sys.stdin.read(100)
    if not re.fullmatch('[a-f0-9]{64}',value):fail('invalid generated root secret')
    write_new(SECRET/'db-root',value.encode(),0o444);write_new(SECRET/'owner',owner().encode(),0o444)
def site_config():return json.loads((SITE_DIR/'site_config.json').read_text())
def verify_marker():
    dbroot()
    return verify_site()

def verify_site():
    conf=site_config()
    if SITE == 'saures-qualification.localhost':
        common = json.loads((SITES/'common_site_config.json').read_text())
        if any(common.get(k) != v for k,v in SAFETY.items()):fail('invalid qualification defaults')
    if conf.get('saures_local_owner')!=owner() or conf.get('db_host')!='db' or str(conf.get('db_port'))!='3306' or any(conf.get(k)!=v for k,v in SAFETY.items()):fail('existing site is not the initialized isolated site')
    return conf
def common_config():
    conf={**SAFETY,'db_host':'db','db_port':3306,'redis_cache':'redis://redis-cache:6379','redis_queue':'redis://redis-queue:6379','redis_socketio':'redis://redis-queue:6379','socketio_port':9000,'webserver_host':'backend','webserver_port':8000}
    if SITE == 'saures-test.localhost':
        conf['workers'] = {'saures_messenger': {'timeout': 300}}
    write_json(SITES/'common_site_config.json',conf)
    (SITES/'apps.txt').write_text('\n'.join(sorted(p.name for p in (BENCH/'apps').iterdir() if p.is_dir()))+'\n')
    assets=SITES/'assets'
    if not assets.exists() and not assets.is_symlink():assets.symlink_to(BENCH/'assets',target_is_directory=True)
def connect():
    import frappe
    os.chdir(SITES);frappe.init(SITE);frappe.connect();return frappe
def configure_site():
    conf=site_config();conf.update(SAFETY,saures_local_owner=owner(),db_host='db',db_port=3306)
    write_json(SITE_DIR/'site_config.json',conf)

def require_no_gateway(frappe):
    """E0-33. Inspect only local OAuth metadata, without fetching credentials or changing rows."""
    if frappe.local.site != SITE or 'mcp_gateway_url' in frappe.conf:
        fail('unexpected connector configuration')
    gateway = '%mcp.bom.frappe.cloud%'
    rows = frappe.db.sql("""SELECT 1 FROM `tabOAuth Client`
                            WHERE name=%s OR app_name=%s OR default_redirect_uri LIKE %s
                               OR redirect_uris LIKE %s LIMIT 1""",
                         ('mcp-gateway', 'ChatGPT and Claude', gateway, gateway))
    if rows not in ([], ()):
        fail('forbidden CRM gateway registration')

@contextlib.contextmanager
def fresh_crm_install(frappe):
    """Only the single-site ops init process may intercept this CRM install hook."""
    import crm
    from crm import hooks
    from crm.api import connector
    target = 'crm.api.connector.ensure_gateway_client'
    if (frappe.local.site != SITE or frappe.__version__ != '16.67.1+saures.2'
            or crm.__version__ != '16.10.0' or connector.CLIENT_ID != 'mcp-gateway'
            or 'mcp_gateway_url' in frappe.conf or frappe.conf.get('install_apps')
            or hooks.after_install != ['crm.install.after_install', target,
                                      'frappe.search.sqlite_search.build_index_in_background']
            or hooks.after_migrate.count(target) != 1 or not callable(connector.ensure_gateway_client)):
        fail('unexpected CRM gateway contract')
    original = connector.ensure_gateway_client
    calls = 0

    def skip_registration():
        nonlocal calls
        calls += 1
        if calls != 1 or frappe.local.site != SITE or frappe.flags.in_install != 'crm':
            fail('unexpected CRM gateway hook invocation')

    # Frappe resolves each dotted name at call time. Keep every other hook and
    # the cached hook lists intact, including when an installation aborts.
    connector.ensure_gateway_client = skip_registration
    try:
        yield
        if calls != 1:
            fail('missing CRM gateway hook')
        require_no_gateway(frappe)
    finally:
        connector.ensure_gateway_client = original

def init_site(admin):
    if SITE_DIR.exists() or SITE_DIR.is_symlink():fail('site exists; no reset/adoption')
    if not isinstance(admin,str) or not 16<=len(admin)<=128 or any(c in admin for c in '\x00\r\n'):fail('invalid fresh test admin password')
    root=dbroot();common_config()
    import frappe
    from frappe.installer import _new_site,install_app
    os.chdir(SITES);frappe.init(SITE,new_site=True)
    try:
        with fresh_crm_install(frappe):
            _new_site('saures_test_'+owner()[:12],SITE,db_root_username='root',db_root_password=root,
                      admin_password=admin,install_apps=['crm'],db_type='mariadb',db_host='db',db_port=3306,
                      force=False,mariadb_user_host_login_scope='%')
    finally:frappe.destroy()
    configure_site();frappe=connect()
    try:
        install_app('saures_crm',verbose=False,force=False)
        from frappe.utils.scheduler import toggle_scheduler
        toggle_scheduler(False);frappe.db.commit()
    finally:frappe.destroy()
    verify()
def verify():
    verify_marker();frappe=connect()
    try:
        import crm
        require_no_gateway(frappe)
        if SITE == 'saures-qualification.localhost':
            from saures_crm.counterparty.install import is_qualification
            if not is_qualification() or frappe.db.get_single_value('System Settings','enable_scheduler'):
                fail('unsafe qualification profile')
        if crm.__version__!='16.10.0' or not frappe.__version__.startswith('16.') or not {'frappe','crm','saures_crm'}.issubset(set(frappe.get_installed_apps())):fail('wrong app versions/site installation')
    finally:frappe.destroy()
def reminders():
    """Only the local task handler runs. Never start a generic scheduler or queue worker."""
    if SITE != 'saures-test.localhost':fail('reminders disabled for qualification')
    import signal
    from threading import Event
    stopped = Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    while not stopped.is_set():
        verify_site()
        frappe = connect()
        try:
            if (any(frappe.conf.get(k) != v for k, v in SAFETY.items())
                    or frappe.db.get_single_value('System Settings', 'enable_scheduler')
                    or frappe.db.exists('Email Account', {'enable_incoming': 1})
                    or frappe.db.exists('Email Account', {'enable_outgoing': 1})
                    or frappe.db.exists('Email Account', {'saures_responsible': ['is', 'not set']})
                    or frappe.db.sql("""SELECT 1 FROM `tabEmail Queue` q
                        LEFT JOIN `tabCommunication` c ON c.name = q.communication
                        WHERE c.saures_key IS NULL OR c.saures_key = ''
                           OR q.email_account != c.email_account LIMIT 1""")):
                fail('Reminder isolation requirements failed')
            from saures_crm.tasks import send_reminders
            send_reminders()
            frappe.db.commit()
        except BaseException:
            frappe.db.rollback()
            raise
        finally:
            frappe.destroy()
        stopped.wait(30)

def backup():
    if SITE != 'saures-test.localhost':fail('qualification backup is not enabled')
    with contextlib.redirect_stdout(io.StringIO()):verify()
    with tempfile.TemporaryDirectory(prefix='saures-backup-') as name:
        p=Path(name)
        cmd=['bench','--site',SITE,'backup','--with-files','--compress','--ignore-backup-conf',
             '--backup-path-conf',str(p/NAMES[0]),'--backup-path-db',str(p/NAMES[1]),
             '--backup-path-files',str(p/NAMES[2]),'--backup-path-private-files',str(p/NAMES[3])]
        subprocess.run(cmd,cwd=BENCH,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=300)
        if set(x.name for x in p.iterdir())!=set(NAMES) or any(not x.is_file() or x.is_symlink() for x in p.iterdir()) or sum(x.stat().st_size for x in p.iterdir())>LIMIT:fail('incomplete or oversized Frappe backup')
        with tarfile.open(fileobj=sys.stdout.buffer,mode='w|') as t:
            for f in NAMES:t.add(p/f,arcname=f,recursive=False)
def check_inner_archive(path):
    total=0
    with tarfile.open(path,'r:*') as archive:
        for entry in archive:
            p=PurePosixPath(entry.name)
            if p.is_absolute() or '..' in p.parts or '\\' in entry.name or not (entry.isfile() or entry.isdir()):fail('unsafe Frappe file archive member')
            total+=entry.size
            if total>LIMIT:fail('file archive uncompressed limit exceeded')
def restore():
    if SITE != 'saures-test.localhost':fail('qualification restore is not enabled')
    # The host admits this operation only on a brand-new, separate project
    # with no frontend ever started; no source/site can be adopted.
    if SITE_DIR.exists() or SITE_DIR.is_symlink():fail('restore site must be absent')
    payload=sys.stdin.buffer.read(LIMIT+1024*1024+1)
    if len(payload)>LIMIT+1024*1024:fail('oversized restore payload')
    with tempfile.TemporaryDirectory(prefix='saures-restore-') as name:
        p=Path(name)
        with tarfile.open(fileobj=io.BytesIO(payload),mode='r:') as t:
            entries=t.getmembers()
            if len(entries)!=4 or {x.name for x in entries}!=set(NAMES) or any(not x.isfile() for x in entries) or sum(x.size for x in entries)>LIMIT:fail('unsafe outer backup inventory')
            for entry in entries:write_new(p/entry.name,t.extractfile(entry).read())
        saved=json.loads((p/NAMES[0]).read_text())
        if saved.get('saures_catalog_test_mode')!=1 or not re.fullmatch('[a-f0-9]{64}',str(saved.get('saures_local_owner',''))):fail('not a local test backup')
        check_inner_archive(p/NAMES[2]);check_inner_archive(p/NAMES[3])
        # Prepare fresh destination first. The official restore implementation
        # internally re-creates ONLY this newly generated isolated site DB.
        init_site(secrets.token_urlsafe(32))
        import frappe
        os.chdir(SITES);frappe.init(SITE)
        try:
            from frappe.commands.site import _restore
            _restore(site=SITE,sql_file_path=str(p/NAMES[1]),db_root_username='root',db_root_password=dbroot(),
                     with_public_files=str(p/NAMES[2]),with_private_files=str(p/NAMES[3]),
                     non_interactive=True,force=False,verbose=False)
        finally:frappe.destroy()
        conf=site_config()
        # Retain destination DB credentials and isolation config; preserve only
        # Frappe's original encryption key needed for encrypted record fields.
        if saved.get('encryption_key'):conf['encryption_key']=saved['encryption_key']
        conf.update(SAFETY,saures_local_owner=owner(),db_host='db',db_port=3306)
        write_json(SITE_DIR/'site_config.json',conf)
        frappe=connect()
        try:
            require_no_gateway(frappe)
            from frappe.utils.scheduler import toggle_scheduler
            from saures_crm import messenger
            toggle_scheduler(False)
            # A restored reservation can no longer have an active sender in this project.
            for name in frappe.get_all(messenger.MESSAGE, filters={"direction":"out","status":messenger.PENDING},
                                       pluck="name"):
                doc=frappe.get_doc(messenger.MESSAGE,name,for_update=True)
                doc.status=messenger.UNKNOWN
                messenger._store(doc)
            frappe.db.commit()
        finally:
            frappe.destroy()
        verify()
if __name__=='__main__':
    try:
        action=sys.argv[1]
        if action=='secret-init':secret_init()
        elif action=='init':init_site(sys.stdin.read(512))
        elif action=='verify':verify()
        elif action=='reminders':reminders()
        elif action=='backup':backup()
        elif action=='restore':restore()
        else:fail('unsupported container operation')
    except Exception as exc:
        # No tracebacks/SQL/config/passphrases in container or host-facing logs.
        print('Isolated operation blocked: '+type(exc).__name__,file=sys.stderr);sys.exit(1)
