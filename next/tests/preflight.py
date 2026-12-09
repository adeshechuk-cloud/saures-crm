"""Non-destructive check for a local full pilot build. Never prints credentials."""
import json,shutil,sys,subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]

def check():
    info={k:bool(shutil.which(k)) for k in ('node','npm','psql','docker')}
    info['python_3_10_or_newer']=sys.version_info>=(3,10)
    info['node_22_or_newer']=False
    if info['node']:
        try:info['node_22_or_newer']=int(subprocess.check_output(['node','--version'],text=True,timeout=5).strip().lstrip('v').split('.')[0])>=22
        except (ValueError,OSError,subprocess.SubprocessError):pass
    packages=json.loads((ROOT/'package.json').read_text())
    missing=[p for p in list(packages['dependencies'])+list(packages['devDependencies']) if not (ROOT/'node_modules'/p/'package.json').is_file()]
    return {'tools':info,'missing_direct_dependencies':missing,'ready_for_build':info['python_3_10_or_newer'] and info['node_22_or_newer'] and info['npm'] and not missing,'note':'No DB connection, DNS check or package installation performed. PostgreSQL service, schema, npm transitive dependencies and integration tests must be verified separately.'}
if __name__=='__main__':
    result=check();print(json.dumps(result,indent=2));sys.exit(0 if result['ready_for_build'] else 2)
