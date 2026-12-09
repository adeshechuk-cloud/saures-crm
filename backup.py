"""Create a consistent SQLite snapshot, including committed WAL changes."""
import argparse, sqlite3, datetime
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('source',type=Path);p.add_argument('--out',type=Path,default=Path('backups'));a=p.parse_args()
if not a.source.is_file():p.error('Source database does not exist')
a.out.mkdir(parents=True,exist_ok=True);target=a.out/(a.source.stem+'-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.sqlite3')
with sqlite3.connect(a.source.resolve().as_uri()+'?mode=ro',uri=True) as src,sqlite3.connect(target) as dst:
    src.backup(dst);assert dst.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
print(target)
