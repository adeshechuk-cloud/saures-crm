"""One local pilot entry point for Windows, Linux and macOS.
Database must already exist on the designated local port. Does not install Docker,
create/delete databases or modify external systems. Prepare only seeds a fresh DB.
"""
from __future__ import annotations
import argparse, getpass, json, os, shutil, subprocess, sys
from pathlib import Path
from urllib.parse import quote
from build_gate import NEXT, GateError, demo_database, preflight, ensure_free_port
from integration_keyring import KeyringError, inject_local_key


def make_url(password):
    if not isinstance(password,str) or not password or any(c in password for c in '\x00\r\n'):
        raise GateError('Invalid database password')
    url='postgresql://saures_demo:'+quote(password,safe='')+'@127.0.0.1:55432/saures_demo?schema=saures_pilot'
    demo_database(url)
    return url


def launch_env(password):
    env=os.environ.copy()
    env.update(DATABASE_URL=make_url(password),SAURES_PILOT_DEMO='1',SAURES_PILOT_WEB='1',SAURES_OLLAMA_ENABLED='0')
    return env


def command(action,install=False):
    if action=='prepare':return [sys.executable,str(NEXT/'tools/build_gate.py'),'--prepare',*(['--install'] if install else [])]
    if action=='start':
        if install:raise GateError('--install is only valid for prepare')
        node=shutil.which('node')
        if not node:raise GateError('Node.js is required')
        for path in ('dist/web/index.html','dist/api/apps/api/src/main.js'):
            if not (NEXT/path).is_file():raise GateError('Build output missing; run prepare on a fresh demo DB or build-only first')
        ensure_free_port()
        return [node,str(NEXT/'dist/api/apps/api/src/main.js')]
    raise GateError('Unknown action')


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('action',choices=['check','prepare','start']);parser.add_argument('--install',action='store_true');args=parser.parse_args()
    if args.install and args.action!='prepare':parser.error('--install requires prepare')
    if args.action=='check':
        info=preflight();info['backup_tools']={t:bool(shutil.which(t)) for t in ('pg_dump','pg_restore')};print(json.dumps(info,indent=2));return 0
    try:
        if not sys.stdin.isatty() or not sys.stdout.isatty():raise GateError('Interactive terminal required; no password in command arguments')
        cmd=command(args.action,args.install);env=launch_env(getpass.getpass('Local PostgreSQL demo password: '))
        if args.action=='start':
            if os.name=='nt':
                if not inject_local_key(env):print('Integration key not provisioned; credential replacement unavailable. Use tools/integration_keyring.py provision.',flush=True)
            print('Open http://127.0.0.1:8790/ (synthetic data only)',flush=True)
        return subprocess.call(cmd,cwd=NEXT,env=env)
    except (GateError,KeyringError,OSError) as exc:print('BLOCKED:',str(exc) if isinstance(exc,(GateError,KeyringError)) else type(exc).__name__,file=sys.stderr);return 1
    except KeyboardInterrupt:return 130
if __name__=='__main__':sys.exit(main())
