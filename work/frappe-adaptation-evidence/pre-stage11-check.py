"""Offline cross-check for the published dossier. Does not grant a gate or replace live CI checks."""
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import zipfile

if not __debug__:
    raise SystemExit("Enable assertions")
root = Path(__file__).resolve().parent
base = root / "e1-8478ddd"
def read(name):
    return json.loads((base / name).read_bytes())

def git(*args):
    return subprocess.check_output(['git', *args], cwd=root).decode().strip()

def rows(file):
    with (base / file).open() as src:
        return list(csv.reader(src, delimiter='\t'))[1:]

def matrix(text):
    data = [s.split('|') for s in text.splitlines() if s.startswith('| ') and not s.startswith('| ID ')]
    result = {r[1].strip():r[3].strip() for r in data}
    assert len(result) == len(data) == 100
    return result

files = {}
for line in (base / "checksums.sha256").read_text().splitlines():
    sha, name = line.split("  ")
    assert Path(name).name == name and name not in files
    assert hashlib.sha256((base / name).read_bytes()).hexdigest() == sha
    files[name] = sha
assert set(files) == {p.name for p in base.iterdir() if p.name != 'checksums.sha256' and not p.name.startswith('.')}
ci = read('github.json')
revision = "8478ddd53b781b75c9901411693ab2ad41afa349"
assert ci["revision"] == revision and git('rev-parse',revision+'^{tree}') == ci['tree']
assert ci['run_id'] == 52389026664 and ci['attempt'] == 1
for name, digest in ci['sha256'].items():
    assert files[name] == digest
with zipfile.ZipFile(base/'frappe-offline.zip') as archive:
    assert sorted(archive.namelist()) == ['frappe-candidate.json','frappe-environment.json']
    for name in archive.namelist():
        assert archive.read(name) == (base / name).read_bytes()
for name in ('build.json','plan.json','frappe-candidate.json','frappe-environment.json','frappe-e1-plan.json'):
    entry = read(name)
    assert entry['revision'] == revision and entry['tree'] == ci['tree']
build = read('build.json')
assert dict(read('frappe-candidate.json'), inputs_sha256=build['inputs_sha256'],
            local_build=build['local_build']) == build
def blob(name):
    return subprocess.check_output(['git','show',revision+':'+name], cwd=root)

for key, digest in build['controls_sha256'].items():
    assert hashlib.sha256(blob(key)).hexdigest() == digest, key
prefix = 'SAURES-CRM-frappe/'
inputs = build['inputs_sha256']
assert len(inputs) == 163
locked = {}
for name in ['messenger','decoder']:
    for line in blob(prefix+'infra/'+name+'.lock').decode().splitlines():
        spec, digest = line.split(' --hash=sha256:')
        wheel = spec.replace('-','_').replace('==','-') + '-py3-none-any.whl'
        locked['infra/vendor/'+wheel] = digest
for line in blob(prefix+'infra/media.lock').decode().splitlines():
    digest, name = line.split()
    locked['infra/media/'+name] = digest
assert len(locked) == 17 and locked.items() <= inputs.items()
for name, digest in inputs.items():
    if name not in locked:
        path = name.replace('app/', 'app/saures_crm/', 1) if name.startswith('app/') else name
        assert hashlib.sha256(blob(prefix + path)).hexdigest() == digest, name
assert hashlib.sha256(json.dumps(build['inputs_sha256'], sort_keys=True).encode()).hexdigest() == build['local_build']['source_sha256']
assert build['local_build']['tests'] == dict(passed=109,skipped=0)
assert build['local_build']['image'] == json.loads((root/'pre-stage11-ops.json').read_bytes())['switch']['image']
assert read('plan.json')['G-E1'] == 'OPEN'
trace = rows('trace.tsv')
assert len(trace) == len({r[2] for r in trace}) == 100 and all(r[0] == revision for r in trace)
gate = build['G-E1']
required = set(gate['test_ids'] + gate['early_contracts'])
related = {i for case in gate['w1'] for i in case['related']}
assert len(required | related) == 133 and {r[2] for r in trace} == {c['id'] for c in gate['w1']} | {k for k in required if not k.startswith('AT-')}
observations = rows('observations.tsv')
assert [r[:8] for r in observations] == [r[:8] for r in trace]
assert Counter(r[9] for r in observations) == dict(PARTIAL=59,NOT_TESTED=41)
assert Counter(r[0] for r in rows("trivy.tsv")) == dict(HIGH=348,CRITICAL=15)
stages = rows('matrix.tsv')
assert len(stages) == len({r[0] for r in stages}) == 100
for col, sha in enumerate(('00f1170','eb564a8','e06ca9ce','899fc45'), 1):
    assert matrix(git('show',sha+':work/frappe-adaptation-evidence/stage10-matrix.md')) == {r[0]:r[col] for r in stages}
assert matrix((root/'stage10-matrix.md').read_text()) == {r[0]:r[5] for r in stages}
assert Counter(r[5] for r in stages) == dict(PASS=90,PARTIAL=1,BLOCKED=6,NOT_TESTED=2,NOT_SUPPORTED=1)
print("Local checksums, CI copies, build, E1 inventory and stage 10 history consistent. G-E1 OPEN.")
