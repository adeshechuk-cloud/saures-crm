"""Run as a dedicated service user; archive validation and no automatic deletion."""
import argparse, os, sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import maintenance

def run(db,destination):
    os.umask(0o077)
    destination.mkdir(parents=True,exist_ok=True,mode=0o700)
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    path=destination/f'saures-{stamp}.zip';maintenance.snapshot(db,path);maintenance.verify(path);return path
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('db',type=Path);p.add_argument('destination',type=Path);a=p.parse_args();print(run(a.db,a.destination))
