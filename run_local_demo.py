"""One-command local demonstration; no external provider, no real records."""
from __future__ import annotations
import argparse, os, sqlite3, sys, threading, webbrowser
from contextlib import closing
from pathlib import Path
from http.server import ThreadingHTTPServer
import server
from desktop_core import instance_lock

class LocalDemoHandler(server.Handler):
    def setup(self):
        super().setup()
        self.connection.settimeout(30)
    def dispatch(self):
        host=f'127.0.0.1:{self.server.server_port}'
        server.require(self.client_address[0]=='127.0.0.1' and self.headers.get('Host')==host,403,'Разрешён только локальный адрес 127.0.0.1')
        origin=self.headers.get('Origin')
        if self.command!='GET':
            server.require(origin=='http://'+host,403,'Недопустимый Origin')
        elif origin:
            server.require(origin=='http://'+host,403,'Недопустимый Origin')
        server.require(not self.headers.get('Transfer-Encoding'),400,'Некорректный способ передачи')
        return super().dispatch()

def check_db(path):
    if path.is_symlink(): raise RuntimeError('Database symlinks are not allowed')
    if not path.exists(): return
    if not path.is_file(): raise RuntimeError('Invalid database path')
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        try: row=db.execute("SELECT value FROM meta WHERE key='mode'").fetchone()
        except sqlite3.Error: row=None
        if row!=('demo',): raise RuntimeError('Existing file is not a SAURES demo database; no changes made')

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--port',type=int,default=8765)
    p.add_argument('--data-dir',type=Path,default=Path.home()/'SAURES-CRM-Demo')
    p.add_argument('--no-browser',action='store_true')
    a=p.parse_args()
    if sys.version_info<(3,10):p.error('Python 3.10+ required')
    if not 1024<=a.port<=65535:p.error('Port must be 1024–65535')
    a.data_dir.mkdir(parents=True,exist_ok=True)
    db=a.data_dir/'demo.sqlite3'
    # Do not inherit model configurations into the sealed local demonstration.
    for key in ('SAURES_OLLAMA_MODEL','SAURES_WHISPER_MODEL'):os.environ.pop(key,None)
    # Lock the data directory even if another instance requests another port.
    with instance_lock(a.data_dir), ThreadingHTTPServer(('127.0.0.1',a.port),LocalDemoHandler) as httpd:
        check_db(db)
        server.DB=db
        server.init(demo=True)
        url=f'http://127.0.0.1:{a.port}'
        print(f'SAURES CRM — DEMO ONLY\n{url}\nDatabase: {db}\nStop: Ctrl+C',flush=True)
        if not a.no_browser:
            threading.Thread(target=lambda:webbrowser.open(url),daemon=True).start()
        try:httpd.serve_forever()
        except KeyboardInterrupt:pass
if __name__=='__main__':
    try:main()
    except (RuntimeError,OSError,sqlite3.Error) as e:sys.exit(str(e))
