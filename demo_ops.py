"""Offline demo operator: check, back up, verify and restore into a NEW workspace."""
import argparse, json, sqlite3, sys, zipfile
from datetime import datetime, timezone
from pathlib import Path
import maintenance
from desktop_core import instance_lock
from run_local_demo import check_db

DEFAULT=Path.home()/'SAURES-CRM-Demo'

def operate(command,root,archive=None,target=None):
    root=Path(root)
    if command=='verify':
        m=maintenance.verify(Path(archive))
        if m['mode']!='demo':raise ValueError('Only demo snapshots are allowed')
        return m
    if command=='restore':
        target=Path(target)
        if target.resolve()==root.resolve():raise ValueError('Choose a new workspace, not the current one')
        if target.exists() and (not target.is_dir() or any(target.iterdir())):raise ValueError('Restore workspace must be new or empty')
        with instance_lock(target):
            return maintenance.restore(Path(archive),target/'demo.sqlite3','demo')
    if command not in ('doctor','backup'):raise ValueError('Unknown command')
    source=root/'demo.sqlite3'
    if not source.is_file():raise ValueError('Demo database does not exist; run CRM first')
    with instance_lock(root):
        check_db(source)
        if command=='doctor':return maintenance.inspect_db(source)
        # Unique name; existing archives are never overwritten.
        if archive is None:
            stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
            archive=root/'backups'/f'demo-{stamp}.zip'
        m=maintenance.snapshot(source,Path(archive));maintenance.verify(Path(archive))
        return {**m,'archive':str(archive),'encrypted':False}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--data-dir',type=Path,default=DEFAULT)
    sub=p.add_subparsers(dest='command',required=True);sub.add_parser('doctor')
    b=sub.add_parser('backup');b.add_argument('--output',type=Path)
    v=sub.add_parser('verify');v.add_argument('archive',type=Path)
    r=sub.add_parser('restore');r.add_argument('archive',type=Path);r.add_argument('target',type=Path)
    a=p.parse_args()
    try:
        print(json.dumps(operate(a.command,a.data_dir,getattr(a,'output',None) or getattr(a,'archive',None),getattr(a,'target',None)),ensure_ascii=False,indent=2))
    except (ValueError,OSError,RuntimeError,sqlite3.Error,zipfile.BadZipFile) as e:p.exit(1,f'Error: {e}\n')
if __name__=='__main__':main()
