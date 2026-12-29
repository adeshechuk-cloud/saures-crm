"""Offline cross-check for the published dossier. Does not grant a gate or replace live CI checks."""
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import zipfile
import sys

if not __debug__:
    raise SystemExit("Enable assertions")
root = Path(__file__).resolve().parent
if sys.argv[1:] not in ([], ["--remediation"]):
    raise SystemExit("Expected --remediation or no argument")
current = bool(sys.argv[1:])
base = root / ('e1-c6ed018' if current else 'e1-8478ddd')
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
revision = "c6ed0189585bcf7cb626612a251f726399029e7a" if current else "8478ddd53b781b75c9901411693ab2ad41afa349"
assert ci["revision"] == revision and git('rev-parse',revision+'^{tree}') == ci['tree']
assert ci['run_id'] == (52460050428 if current else 52389026664) and ci['attempt'] == 1
assert set(ci["sha256"]) == {"frappe-candidate.json", "frappe-e1-plan.json", "frappe-environment.json", "frappe-offline.zip"}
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
assert len(inputs) == (183 if current else 163)
locked = {}
for name in ['messenger','decoder']:
    for line in blob(prefix+'infra/'+name+'.lock').decode().splitlines():
        spec, digest = line.split(' --hash=sha256:')
        wheel = spec.replace('-','_').replace('==','-') + '-py3-none-any.whl'
        locked['infra/vendor/'+wheel] = digest
for line in blob(prefix+'infra/media.lock').decode().splitlines():
    digest, name = line.split()
    locked['infra/media/'+name] = digest
if current:
    for group in ('os-patches', 'js-patches', 'runtime-patches'):
        for line in blob(prefix + 'infra/' + group + '.lock').decode().splitlines():
            digest, name = line.split()
            locked['infra/' + group + '/' + name] = digest
assert len(locked) == (32 if current else 17) and locked.items() <= inputs.items()
for name, digest in inputs.items():
    if name not in locked:
        path = name.replace('app/', 'app/saures_crm/', 1) if name.startswith('app/') else name
        assert hashlib.sha256(blob(prefix + path)).hexdigest() == digest, name
assert hashlib.sha256(json.dumps(build['inputs_sha256'], sort_keys=True).encode()).hexdigest() == build['local_build']['source_sha256']
assert build['local_build']['tests'] == dict(passed=109,skipped=0)
if current:
    image = build['local_build']['image']
    assert read('plan.json')['foundation']['G-E0-FOUNDATION'] == 'GATE_PASS_TECH'
    assert image == read("recovery.json")["image"] and read("recovery.json")["corrupt_rejected"] is True
    assert read("recovery.json")["pitr_rows"] == [1, 2]
    assert read("recovery.json")["source"] != read("recovery.json")["target"]
    assert 0 < read("recovery.json")["snapshot"] <= read("recovery.json")["cutoff"] <= read("age.json")["now"]
    assert read("recovery.json")["matched"]["Saures Creation Receipt"] >= 2
    age = read("age.json")
    assert age["image"] == image and age["now"] < age["backup_due"]
    assert age["backup_due"] == read("recovery.json")["snapshot"] + 900
    assert age["binlog_due"] == read("recovery.json")["cutoff"] + 900
    obs = read("obs.json")
    assert obs["image"] == read("isolation.json")["image"] == image
    assert obs["project"] == read("recovery.json")["source"] == read("isolation.json")["project"]
    assert obs["ping_status"] == 200 and obs["tls"]["websocket"] == 101
    end = obs["report"]["window_epoch"] // 60 * 60
    assert [r["end"] for r in obs["minutes"]] == list(range(end-240,end+1,60))
    assert all(0 <= r["errors_5xx"] <= r["requests"] and r["p95_ms"] >= 0 for r in obs["minutes"])
    sources = {digest for path,digest in locked.items() if path.endswith(".tgz")}
    assert len(sources) == 7 and sources == {r[3] for r in rows("npm-licenses.tsv")}
    logs = read("logs.json")
    assert set(logs) == {"backend","frontend","db","worker","scheduler","websocket","redis-queue","redis-cache","local_files"}
    for row in logs.values():
        assert set(row) == {"lines","bot","authorization","session","private_key"}
        assert type(row["lines"]) == int and row["lines"] >= 0
        assert all(type(value) == int and value == 0 for key, value in row.items() if key != "lines")
else:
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
assert Counter(r[9] for r in observations) == (dict(PARTIAL=61, NOT_TESTED=39) if current else dict(PARTIAL=59, NOT_TESTED=41))
if current:
    assert all(r[7] == "REVIEW_PENDING" for r in rows("trivy.tsv"))
    assert sum(int(n) for sha, _, _, n in rows("counts.tsv") if sha == image) == len(rows("trivy.tsv"))
assert Counter(r[0] for r in rows("trivy.tsv")) == (dict(HIGH=127,CRITICAL=2) if current else dict(HIGH=348,CRITICAL=15))
stages = rows('matrix.tsv')
assert len(stages) == len({r[0] for r in stages}) == 100
if current:
    assert {r[0]:r[8] for r in stages if r[8] != "NOT_TESTED"} == {
        "MAX-12":"PASS", "TG-03":"PASS", "REC-04":"PASS", "ACL-06":"PARTIAL"}
    with (root/"e1-8478ddd"/"matrix.tsv").open() as src:
        assert [r[:8] for r in stages] == list(csv.reader(src, delimiter="\t"))[1:]
for col, sha in enumerate(('00f1170','eb564a8','e06ca9ce','899fc45'), 1):
    assert matrix(git('show',sha+':work/frappe-adaptation-evidence/stage10-matrix.md')) == {r[0]:r[col] for r in stages}
assert matrix((root/'stage10-matrix.md').read_text()) == {r[0]:r[5] for r in stages}
assert Counter(r[5] for r in stages) == dict(PASS=90,PARTIAL=1,BLOCKED=6,NOT_TESTED=2,NOT_SUPPORTED=1)
print("Local checksums, CI copies, build, E1 inventory and stage 10 history consistent. G-E1 OPEN.")
