"""Read-only administrator diagnostics, no file paths or credentials exposed."""
import shutil, sqlite3, sys

def dispatch(h,c,u,path,method,p,s):
    if path!='/api/v1/system/diagnostics': return False
    s.require(u['role']=='admin',403,'Только администратор')
    s.require(method=='GET',405,'Метод не поддерживается')
    mode=c.execute("SELECT value FROM meta WHERE key='mode'").fetchone()[0]
    h.send(200,{'version':s.VERSION,'mode':mode,'database':'SQLite','database_status':'ok','database_bytes':s.DB.stat().st_size,'free_bytes':shutil.disk_usage(s.DB.parent).free,'journal_mode':c.execute('PRAGMA journal_mode').fetchone()[0],'sqlite_version':sqlite3.sqlite_version,'python_version':'.'.join(map(str,sys.version_info[:3])),'deployment':'staging-https' if hasattr(h.server,'public_host') else 'local-test','external_integrations':'disabled','production_ready':False})
    return True
