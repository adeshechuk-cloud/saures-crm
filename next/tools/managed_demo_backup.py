"""Encrypted backup of a stopped, protected Windows managed DEMO (not production).

CLI offers backup and authenticated file verification only. The deliberately
unadmitted restore helper is restricted to freshly owned test fixtures under work.
No password, decrypted SQL or pg_dump file is written to disk by this tool.
"""
from __future__ import annotations
import argparse,getpass,os,re,subprocess,sys
from pathlib import Path
import pilot_backup as enc
import pilot_demo_cluster as managed
import pilot_windows as win
from build_gate import GateError,NEXT
from integration_keyring import KeyringError,check_path

TRANSIENT=enc.SESSION_TABLES+('pilot_auth_challenges','pilot_auth_rate_limits')
FORBIDDEN=('pilot_integration_accounts','pilot_integration_account_secrets','pilot_auth_factors','pilot_auth_recovery')
MAX_DATABASE=96*1024*1024
MAX_SQL=128*1024*1024


def revision():return bytes.fromhex(managed.fingerprint())


def expected_tables():
    sql='\n'.join((NEXT/'migration'/n).read_text(encoding='utf-8') for n in managed.SCRIPT_NAMES)
    return ','.join(sorted(set(re.findall(r'CREATE TABLE (?:saures_pilot\.)?(\w+)\s*\(',sql,re.I))))


def checked_file(path):
    # Reject parent traversal before the lexical owned-directory containment
    # check, including paths whose traversal would resolve to the protected DB.
    path=Path(path)
    if '..' in path.parts:raise enc.BackupError('Parent traversal is not a valid managed backup path')
    absolute=check_path(path.absolute()) # rejects all existing redirected components
    return absolute.resolve(strict=False)


def preflight_owner(directory):
    """Reject absent, incomplete, unverified or nonmatching owner state before launch."""
    directory=Path(directory)
    if not managed.secret_path(directory).is_file() or not managed.ready_path(directory).is_file():
        raise enc.BackupError('Initialized protected managed DEMO required; no new cluster created')
    # OwnedCluster repeats this check under its exclusive cluster lock before starting.
    managed.load_secrets(directory)
    import json
    if json.loads(managed.ready_path(directory).read_text(encoding='utf-8'))!=managed.ready_identity(directory):
        raise enc.BackupError('Protected DEMO configuration/schema differs')


def bounded_tool(cluster,name,args,*,payload=None,limit=enc.MAX_DUMP):
    exe=managed.tool(name)
    if Path(exe).parent!=Path(cluster.psql_exe).parent:raise enc.BackupError('PostgreSQL tools must use the owned installation')
    env={**cluster.base_env,'PGPASSWORD':cluster.cfg['demo_password'],'PGCONNECT_TIMEOUT':'5'}
    try:
        p=subprocess.run([exe,*args],cwd=cluster.directory,env=env,input=payload,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=180,creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError,subprocess.SubprocessError):raise enc.BackupError(name+' did not complete') from None
    if p.returncode:raise enc.BackupError(name+' failed (exit '+str(p.returncode)+')')
    if len(p.stdout)>limit:raise enc.BackupError(name+' output exceeds managed backup limit')
    return p.stdout


def verify_tools(cluster):
    for tool in ('pg_dump','pg_restore'):
        if not re.search(rb'\(PostgreSQL\) 16(?:\.|\s|$)',bounded_tool(cluster,tool,['--version'],limit=1024)):
            raise enc.BackupError('PostgreSQL 16 backup tools required')


def backup_owned(cluster,path,passphrase):
    """Only called while exclusive cluster ownership is held, no API listener."""
    enc.validate_passphrase(passphrase)
    file=checked_file(path)
    if file.exists() or file.is_relative_to(cluster.directory.parent.resolve()):raise enc.BackupError('Backup destination exists or belongs to the owned database directory')
    managed.exclusive_port(win.PORT)
    cluster.verify_sql()
    if cluster.sql(enc.TABLES_SQL)!=expected_tables():raise enc.BackupError('Owned database inventory differs from this full managed schema')
    if cluster.sql("SELECT count(*) FROM pg_namespace WHERE nspname NOT IN ('pg_catalog','information_schema','public','saures_pilot') AND nspname NOT LIKE 'pg_%';")!='0':
        raise enc.BackupError('Extra schemas are not supported by this managed backup')
    for table in FORBIDDEN:
        if cluster.sql('SELECT EXISTS(SELECT 1 FROM saures_pilot.'+table+');')!='f':
            raise enc.BackupError('Provider configuration or enrolled MFA present; managed synthetic backup refused')
    size=cluster.sql('SELECT pg_database_size(current_database());')
    if not size.isdecimal() or int(size)>MAX_DATABASE:raise enc.BackupError('Managed backup size limit exceeded')
    verify_tools(cluster)
    cluster.sql(None,file=NEXT/'migration/verify_integrations.sql')
    cluster.verify_process()
    dump=bounded_tool(cluster,'pg_dump',[*enc.CONN,'--format=custom','--schema=saures_pilot','--no-owner',*[f'--exclude-table-data=saures_pilot.{name}' for name in TRANSIENT]])
    cluster.verify_sql()
    enc.exclusive_write(file,enc.seal(dump,passphrase,revision=revision()))


def backup(path,passphrase):
    enc.validate_passphrase(passphrase)
    file=checked_file(path)
    if file.exists():raise enc.BackupError('Backup destination already exists')
    directory=win.state_directory()/'owned-db'
    preflight_owner(directory)
    with managed.OwnedCluster(directory) as cluster:backup_owned(cluster,file,passphrase)


def validated_dump(path,passphrase):
    return enc.unseal(enc.read_bounded(checked_file(path),enc.HEADER_SIZE+16+enc.MAX_DUMP),passphrase,revision=revision())


class RehearsalCluster(managed.OwnedCluster):
    """Internal disposable empty target, never a launcher-admissible state."""
    def __init__(self,directory):
        directory=Path(directory)
        if not directory.is_absolute() or directory.name!='owned-db' or not re.fullmatch(r'mvp-r31-restore-[a-f0-9]{10,24}',directory.parent.name) or directory.parent.parent.resolve()!=NEXT.parents[1].resolve() or directory.parent.exists():
            raise enc.BackupError('Separate new work restore fixture required; no owner target accepted')
        super().__init__(directory,'unused-synthetic-rehearsal-password')
    def bootstrap(self):
        self.verify_sql(False)
        self.sql("CREATE ROLE saures_demo LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD '"+self.cfg['demo_password']+"';\nCREATE DATABASE saures_demo OWNER saures_demo;",owner=True,database='postgres')
        # Intentionally no initialized marker, no schema, no administrator.


def restore_rehearsal(cluster,path,passphrase):
    if type(cluster) is not RehearsalCluster or managed.ready_path(cluster.directory).exists():raise enc.BackupError('Restore is restricted to unadmitted fresh test fixtures')
    # Wrong passphrase, tampered file or schema mismatch stops before any SQL write.
    dump=validated_dump(path,passphrase)
    managed.exclusive_port(win.PORT)
    cluster.verify_sql(False)
    if cluster.sql(enc.IDENTITY)!='saures_demo|saures_demo|f':raise enc.BackupError('Restore target is not an empty dedicated database')
    verify_tools(cluster)
    # Retain ACLs (no --no-acl). No --clean or --create; no decrypted disk files.
    sql=bounded_tool(cluster,'pg_restore',['--no-owner','--exit-on-error','--file=-'],payload=dump,limit=MAX_SQL).decode('utf-8')
    verify=enc.validation_sql(inventory=expected_tables(),session_tables=TRANSIENT)
    guard="""
SET LOCAL search_path=pg_catalog;
DO $$ BEGIN
 IF (SELECT value FROM saures_pilot.meta WHERE key='mode') IS DISTINCT FROM 'demo'
    OR EXISTS(SELECT 1 FROM saures_pilot.meta WHERE key='owned-local-demo:'||current_setting('saures.rehearsal_token'))
    OR (SELECT count(*) FROM saures_pilot.meta WHERE key LIKE 'owned-local-demo:%')<>1
    OR EXISTS(SELECT 1 FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a WHERE p.oid='saures_pilot.auth_restore_ready()'::regprocedure AND a.grantee=0 AND a.privilege_type='EXECUTE')
    OR EXISTS(SELECT 1 FROM pg_class c CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a WHERE c.oid='saures_pilot.pilot_auth_fence'::regclass AND a.grantee=0)
    OR EXISTS(SELECT 1 FROM pg_class c CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a WHERE c.oid='saures_pilot.pilot_client_timeline_comments'::regclass AND a.grantee=0)
    OR EXISTS(SELECT 1 FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a WHERE p.oid='saures_pilot.r31_timeline_comment_immutable()'::regprocedure AND a.grantee=0)
    OR NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid='saures_pilot.pilot_client_timeline_comments'::regclass AND tgfoid='saures_pilot.r31_timeline_comment_immutable()'::regprocedure AND tgname='pilot_client_timeline_comments_immutable' AND tgtype=27 AND tgenabled IN ('O','A'))
    OR NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid='saures_pilot.pilot_client_timeline_comments'::regclass AND tgfoid='saures_pilot.r31_timeline_comment_immutable()'::regprocedure AND tgname='pilot_client_timeline_comments_no_truncate' AND tgtype=34 AND tgenabled IN ('O','A'))
 THEN RAISE EXCEPTION 'Restored synthetic ownership or protected ACL differs'; END IF;
END $$;
UPDATE saures_pilot.pilot_auth_fence SET admitted_timeline='00000000',reset_at=clock_timestamp();
DO $$ BEGIN IF saures_pilot.auth_restore_ready() THEN RAISE EXCEPTION 'Rehearsal must remain unadmitted'; END IF; END $$;
"""
    token=cluster.cfg['cluster_token']
    if not re.fullmatch('[a-f0-9]{64}',token):raise enc.BackupError('Invalid rehearsal identity')
    cluster.sql("BEGIN;\nSET LOCAL saures.rehearsal_token='"+token+"';\n"+sql+'\n'+verify+'\n'+guard+'\nCOMMIT;\n')


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=['backup','verify']);p.add_argument('file',type=Path);args=p.parse_args()
    try:
        if not sys.stdin.isatty() or not sys.stdout.isatty():raise enc.BackupError('Interactive terminal required; no password arguments/environment')
        passphrase=getpass.getpass('Backup passphrase (16+ characters): ')
        if args.action=='backup':
            if passphrase!=getpass.getpass('Repeat backup passphrase: '):raise enc.BackupError('Passphrases differ')
            if input('Confirm the stopped synthetic owned DEMO backup (type BACKUP): ').strip()!='BACKUP':raise enc.BackupError('Backup not confirmed')
            backup(args.file,passphrase)
        else:validated_dump(args.file,passphrase)
        print('OK:',args.action,'(encrypted managed DEMO only; no restore admission)');return 0
    except (enc.BackupError,GateError,KeyringError,OSError,ValueError) as ex:
        print('BLOCKED:',str(ex) if isinstance(ex,(enc.BackupError,GateError,KeyringError)) else type(ex).__name__,file=sys.stderr);return 1
if __name__=='__main__':raise SystemExit(main())
