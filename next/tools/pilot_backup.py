"""Encrypted same-schema backup/restore for the isolated synthetic PostgreSQL pilot.
No destructive commands, network targets other than the dedicated loopback DB,
external provider calls, or production support. Restore only trusted own backups.
"""
from __future__ import annotations
import argparse, getpass, hashlib, os, re, secrets, shutil, subprocess, sys, tempfile
from pathlib import Path
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag
from build_gate import NEXT, GateError, demo_database, check_fresh, ensure_free_port
from pilot_launch import make_url

MAGIC = b'SAURES-PG-DEMO\x01'
MAX_DUMP = 64 * 1024 * 1024
ROUNDS = 600_000
SESSION_TABLES = ('pilot_sessions', 'pilot_partner_sessions', 'pilot_customer_sessions')
HEADER_SIZE = len(MAGIC) + 32 + 16 + 12

class BackupError(RuntimeError): pass

def schema_id():
    h = hashlib.sha256()
    for name in ('schema.sql', 'core.sql'):
        data = (NEXT/'migration'/name).read_bytes()
        h.update(name.encode()+b'\0'+hashlib.sha256(data).digest())
    return h.digest()

def validate_passphrase(passphrase):
    if not isinstance(passphrase,str) or not 16 <= len(passphrase) <= 1024:
        raise BackupError('Use a backup passphrase of 16–1024 characters')

def key(passphrase, salt):
    validate_passphrase(passphrase)
    return hashlib.pbkdf2_hmac('sha256',passphrase.encode('utf-8'),salt,ROUNDS,32)

def seal(dump, passphrase, *, revision=None):
    if not dump.startswith(b'PGDMP') or not 5 < len(dump) <= MAX_DUMP:
        raise BackupError('Invalid or oversized PostgreSQL custom archive')
    salt,nonce=secrets.token_bytes(16),secrets.token_bytes(12)
    revision=schema_id() if revision is None else revision
    if not isinstance(revision,bytes) or len(revision)!=32:raise BackupError('Invalid backup schema revision')
    header=MAGIC+revision+salt+nonce
    return header+AESGCM(key(passphrase,salt)).encrypt(nonce,dump,header)

def unseal(blob, passphrase, *, revision=None):
    if not HEADER_SIZE+16+5 < len(blob) <= HEADER_SIZE+16+MAX_DUMP or not blob.startswith(MAGIC):
        raise BackupError('Invalid or oversized encrypted pilot backup')
    header=blob[:HEADER_SIZE];off=len(MAGIC)
    revision=schema_id() if revision is None else revision
    if not isinstance(revision,bytes) or len(revision)!=32 or header[off:off+32]!=revision:raise BackupError('Backup belongs to a different source schema revision')
    salt=header[off+32:off+48];nonce=header[-12:]
    try:dump=AESGCM(key(passphrase,salt)).decrypt(nonce,blob[HEADER_SIZE:],header)
    except InvalidTag:raise BackupError('Backup authentication failed (password or file)') from None
    if not dump.startswith(b'PGDMP'):raise BackupError('Invalid decrypted archive')
    return dump

def read_bounded(path,limit):
    with Path(path).open('rb') as f: data=f.read(limit+1)
    if len(data)>limit:raise BackupError('File exceeds the pilot size limit')
    return data

def exclusive_write(path,data):
    path=Path(path)
    # O_EXCL refuses existing paths including symlinks; restrictive Unix mode.
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(data);f.flush();os.fsync(f.fileno())
    except BaseException:
        path.unlink(missing_ok=True);raise

def db_env(url):
    password=demo_database(url)
    env={k:v for k,v in os.environ.items() if not k.startswith('PG')}
    env.update(PGPASSWORD=password,PGCONNECT_TIMEOUT='5')
    return env

CONN=['-h','127.0.0.1','-p','55432','-U','saures_demo','-d','saures_demo','--no-password']
IDENTITY="SELECT current_database(),current_user,EXISTS(SELECT 1 FROM pg_namespace WHERE nspname='saures_pilot');"

def run(tool,args,env):
    executable=shutil.which(tool)
    if not executable:raise BackupError(tool+' is required')
    try:
        p=subprocess.run([executable,*args],env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=180,check=False)
    except (OSError,subprocess.TimeoutExpired):raise BackupError(tool+' did not complete') from None
    # Do not echo SQL/data/errors (may contain confidential strings).
    if p.returncode:raise BackupError(f'{tool} failed (exit {p.returncode}); no success recorded')
    return p.stdout.decode('utf-8','replace').strip()

def psql(args,env):return run('psql',['-X','-v','ON_ERROR_STOP=1',*CONN,*args],env)

def expected_tables():
    sql='\n'.join((NEXT/'migration'/n).read_text(encoding='utf-8') for n in ('schema.sql','core.sql'))
    return ','.join(sorted(set(re.findall(r'CREATE TABLE (?:saures_pilot\.)?(\w+)\s*\(',sql,re.I))))

TABLES_SQL="SELECT string_agg(tablename,',' ORDER BY tablename COLLATE \"C\") FROM pg_catalog.pg_tables WHERE schemaname='saures_pilot';"

def check_versions(env):
    server=psql(['-At','-c','SHOW server_version_num;'],env)
    if not server.isdecimal() or int(server)//10000!=16:raise BackupError('PostgreSQL server major version 16 required')
    for tool in ('psql','pg_dump','pg_restore'):
        result=run(tool,['--version'],env)
        if not re.search(r'\(PostgreSQL\) 16(?:\.|\s|$)',result):raise BackupError(tool+' major version 16 required')

def require_database(env,fresh):
    result=psql(['-At','-c',IDENTITY],env)
    if fresh:check_fresh(result)
    elif result!='saures_demo|saures_demo|t' or psql(['-At','-c',"SELECT value FROM saures_pilot.meta WHERE key='mode';"],env)!='demo':
        raise BackupError('Only an existing synthetic saures_pilot database can be backed up')
    if not fresh and psql(['-At','-c',TABLES_SQL],env)!=expected_tables():raise BackupError('Live table inventory differs from this pilot revision')
    check_versions(env)

def validation_sql(*, inventory=None, session_tables=SESSION_TABLES):
    """Use existing checks inside restore's single psql transaction, not a nested BEGIN/COMMIT."""
    lines=(NEXT/'migration/verify_integrations.sql').read_text(encoding='utf-8').splitlines()
    begin='BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;'
    if lines.count(begin)!=1 or lines.count('COMMIT;')!=1:raise BackupError('Unexpected validation script structure')
    body='\n'.join(line for line in lines if line not in (begin,'COMMIT;'))+'\n'
    inventory=expected_tables() if inventory is None else inventory
    if not re.fullmatch(r'[a-z0-9_]+(?:,[a-z0-9_]+)*',inventory):raise BackupError('Invalid expected table inventory')
    body+=f"DO $$ BEGIN IF ({TABLES_SQL.rstrip(';')}) IS DISTINCT FROM '{inventory}' THEN RAISE EXCEPTION 'Restored table inventory differs'; END IF; END $$;\n"
    # Session data was excluded on dump; fail atomically if any unexpectedly exist.
    for name in session_tables:
        if not re.fullmatch(r'[a-z0-9_]+',name):raise BackupError('Invalid expected session table')
        body+=f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM saures_pilot.{name}) THEN RAISE EXCEPTION 'Restored sessions must be empty'; END IF; END $$;\n"
    return body

def backup(path, passphrase, url):
    validate_passphrase(passphrase)  # validate before performing DB operations
    if Path(path).exists():raise BackupError('Destination already exists')
    env=db_env(url);ensure_free_port();require_database(env,False)
    psql(['-f',str(NEXT/'migration/verify_integrations.sql')],env)
    with tempfile.TemporaryDirectory(prefix='saures-pg-backup-') as tmp:
        dump=Path(tmp)/'demo.dump'
        run('pg_dump',[*CONN,'--format=custom','--schema=saures_pilot','--no-owner','--no-acl',*[f'--exclude-table-data=saures_pilot.{name}' for name in SESSION_TABLES],'--file',str(dump)],env)
        exclusive_write(path,seal(read_bounded(dump,MAX_DUMP),passphrase))

def restore(path,passphrase,url):
    dump=unseal(read_bounded(path,HEADER_SIZE+16+MAX_DUMP),passphrase)
    env=db_env(url);ensure_free_port();require_database(env,True)
    with tempfile.TemporaryDirectory(prefix='saures-pg-restore-') as tmp:
        source=Path(tmp)/'demo.dump';sql=Path(tmp)/'restore.sql';verify=Path(tmp)/'verify.sql'
        exclusive_write(source,dump)
        run('pg_restore',['--no-owner','--no-acl','--exit-on-error','--file',str(sql),str(source)],env)
        verify.write_text(validation_sql(),encoding='utf-8')
        # The dump is our own authenticated custom archive. Never accept third-party SQL.
        # No --clean or --create; validation failure rolls back schema creation and data.
        psql(['--single-transaction','-f',str(sql),'-f',str(verify)],env)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=['backup','verify','restore']);p.add_argument('file',type=Path);args=p.parse_args()
    try:
        if not sys.stdin.isatty():raise BackupError('Interactive terminal required for backup passphrase')
        password=getpass.getpass('Backup passphrase: ')
        if args.action=='backup' and password!=getpass.getpass('Repeat passphrase: '):raise BackupError('Passphrases differ')
        if args.action in ('backup','restore'):
            url=os.environ.get('DATABASE_URL') or make_url(getpass.getpass('Local PostgreSQL demo password: '))
            (backup if args.action=='backup' else restore)(args.file,password,url)
        else:unseal(read_bounded(args.file,HEADER_SIZE+16+MAX_DUMP),password)
        print('OK:',args.action,'(synthetic pilot only)');return 0
    except (BackupError,GateError,OSError,ValueError) as e:
        print('BLOCKED:',e if isinstance(e,(BackupError,GateError)) else type(e).__name__,file=sys.stderr);return 1
if __name__=='__main__':sys.exit(main())
