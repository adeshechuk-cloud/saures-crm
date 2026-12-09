"""Local operator tools. Never restore over an existing database."""
import argparse, hashlib, json, os, shutil, sqlite3, sys, tempfile, zipfile
from datetime import datetime, timezone
from contextlib import closing
from pathlib import Path
ROOT=Path(__file__).resolve().parent
MAX_BYTES=2*1024**3

def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''): h.update(chunk)
    return h.hexdigest()

def inspect_db(path, full=True):
    if not path.is_file(): raise ValueError('Database does not exist')
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=10)) as c:
        check=c.execute('PRAGMA '+('integrity_check' if full else 'quick_check')).fetchall()
        if check!=[('ok',)] or c.execute('PRAGMA foreign_key_check').fetchone(): raise ValueError('Database integrity check failed')
        mode=c.execute("SELECT value FROM meta WHERE key='mode'").fetchone()
        if not mode or mode[0] not in ('demo','local'): raise ValueError('Invalid CRM database mode')
        tables={r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'users','sessions','clients','meta'}<=tables: raise ValueError('Invalid CRM database schema')
        return {'mode':mode[0],'integrity':'ok','tables':len(tables),'bytes':path.stat().st_size}

def publish(src,dest):
    # Exclusive creation; never overwrite. Delete incomplete output on failure.
    dest.parent.mkdir(parents=True,exist_ok=True)
    with src.open('rb') as i:
        o=os.fdopen(os.open(dest,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'wb')
        try:
            with o: shutil.copyfileobj(i,o); o.flush(); os.fsync(o.fileno())
        except BaseException:
            dest.unlink(missing_ok=True); raise

def snapshot(source,out):
    if not source.is_file(): raise ValueError('Database does not exist')
    if out.exists(): raise FileExistsError(out)
    with tempfile.TemporaryDirectory() as td:
        db=Path(td)/'database.sqlite3'; package=Path(td)/'snapshot.zip'
        with closing(sqlite3.connect(source.resolve().as_uri()+'?mode=ro',uri=True,timeout=10)) as src,closing(sqlite3.connect(db)) as dst: src.backup(dst)
        info=inspect_db(db)
        if db.stat().st_size>MAX_BYTES: raise ValueError('Snapshot exceeds 2 GiB limit')
        manifest={'format':1,'backup_tool_version':(ROOT/'VERSION').read_text().strip(),'created':datetime.now(timezone.utc).isoformat(),'mode':info['mode'],'bytes':db.stat().st_size,'sha256':digest(db)}
        with zipfile.ZipFile(package,'w',zipfile.ZIP_DEFLATED) as z:
            z.write(db,'database.sqlite3'); z.writestr('manifest.json',json.dumps(manifest,indent=2))
        publish(package,out)
        return manifest

def unpack(archive,db):
    with zipfile.ZipFile(archive) as z:
        if sorted(z.namelist())!=['database.sqlite3','manifest.json']: raise ValueError('Invalid snapshot members')
        if z.getinfo('manifest.json').file_size>16384 or z.getinfo('database.sqlite3').file_size>MAX_BYTES: raise ValueError('Snapshot size exceeds limit')
        m=json.loads(z.read('manifest.json'))
        if not isinstance(m,dict) or m.get('format')!=1 or m.get('mode') not in ('demo','local') or m.get('bytes')!=z.getinfo('database.sqlite3').file_size: raise ValueError('Invalid manifest')
        with z.open('database.sqlite3') as src,db.open('xb') as dst: shutil.copyfileobj(src,dst)
    if digest(db)!=m.get('sha256'): raise ValueError('Snapshot checksum mismatch')
    info=inspect_db(db)
    if info['mode']!=m['mode']: raise ValueError('Snapshot mode mismatch')
    return m

def verify(archive):
    with tempfile.TemporaryDirectory() as td: return unpack(archive,Path(td)/'database.sqlite3')

def restore(archive,target,mode):
    if any(Path(str(target)+suffix).exists() for suffix in ('','-wal','-shm','-journal')): raise FileExistsError('Restore target must be new; stop server and choose a different filename')
    with tempfile.TemporaryDirectory() as td:
        db=Path(td)/'database.sqlite3'; m=unpack(archive,db)
        if m['mode']!=mode: raise ValueError('Requested mode does not match snapshot')
        with closing(sqlite3.connect(db)) as c, c:
            c.execute('DELETE FROM sessions')
            for table in ('partner_sessions','client_sessions'):
                if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone(): c.execute('DELETE FROM '+table)
        with closing(sqlite3.connect(db)) as c: c.execute('PRAGMA journal_mode=DELETE')
        inspect_db(db); publish(db,target)
        return {'mode':mode,'sessions_revoked':True,'target':str(target)}

def main():
    p=argparse.ArgumentParser(description=__doc__); sub=p.add_subparsers(dest='command',required=True)
    b=sub.add_parser('backup'); b.add_argument('source',type=Path); b.add_argument('output',type=Path)
    v=sub.add_parser('verify'); v.add_argument('archive',type=Path)
    r=sub.add_parser('restore'); r.add_argument('archive',type=Path); r.add_argument('target',type=Path); r.add_argument('--mode',choices=['demo','local'],required=True)
    d=sub.add_parser('doctor'); d.add_argument('source',type=Path)
    a=p.parse_args()
    try:
        result={'backup':lambda:snapshot(a.source,a.output),'verify':lambda:verify(a.archive),'restore':lambda:restore(a.archive,a.target,a.mode),'doctor':lambda:inspect_db(a.source)}[a.command]()
        print(json.dumps(result,ensure_ascii=False,indent=2))
    except (OSError,ValueError,sqlite3.Error,zipfile.BadZipFile,RuntimeError) as e: p.exit(1,f'Error: {e}\n')
if __name__=='__main__':main()
