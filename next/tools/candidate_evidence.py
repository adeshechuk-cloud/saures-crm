"""Collect observed CI evidence. Inspection never authorizes promotion."""
import argparse
import csv
import zipfile

from gate_policy import gate_findings
import hashlib
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPO = 'adeshechuk-cloud/saures-crm'
BASELINE = 'b1baad77f2b131219fb73721f49da4419726df3c'
WORKFLOW = '.github/workflows/release-validation.yml'
JOBS = {'local-regression', 'target / core', 'postgres-recovery / backup-restore', 'qualification'}
ARTIFACTS = {'saures-local-regression-evidence', 'saures-build-gate-evidence', 'saures-qualification-result'}
HASH = re.compile(r'sha256:[a-f0-9]{64}')


def command(*args):
    return subprocess.check_output(args, cwd=ROOT, text=True, timeout=30).strip()


def api(resource):
    return json.loads(command('gh', 'api', f'repos/{REPO}/actions/{resource}'))


def digest(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def requirements():
    with (ROOT / 'docs/spec/trace-222.tsv').open(encoding='utf-8', newline='') as source:
        rows = list(csv.DictReader(source, delimiter='\t'))
    relevant = [row for row in rows if row['Этап'] == 'E1' and row['MVP A'] == 'Да']
    scope_ids = sorted({row['ID'] for row in relevant})
    test_ids = sorted({row['AT'] for row in relevant if row['AT']})
    # DD/OWN stage declarations are canonical in the immutable workbook.
    from openpyxl import load_workbook
    spec = ROOT / 'docs/spec/2.2.2-tech'
    workbook = load_workbook(next(spec.glob('*.xlsx')), read_only=True, data_only=True)
    try:
        for row in list(workbook['DD_OWN'].values)[1:]:
            if row[0] and row[1] == 'E1':
                test_ids.append(row[0])
    finally:
        workbook.close()
    return scope_ids, sorted(set(test_ids))


def archive_evidence(valid, files):
    observed = []
    results = []
    for item in valid:
        archive = files.get(str(item['id']))
        local = None
        if archive:
            with archive.open('rb') as handle:
                local = hashlib.file_digest(handle, 'sha256').hexdigest()
            if 'sha256:' + local != item['digest']:
                raise ValueError(f'Artifact digest mismatch: {item["id"]}')
            if item['name'] == 'saures-build-gate-evidence':
                with zipfile.ZipFile(archive) as bundle:
                    for member in bundle.infolist():
                        if Path(member.filename).name == 'report.json' and member.file_size <= 1024**2:
                            results.extend(json.loads(bundle.read(member)))
        observed.append({'id': item['id'], 'name': item['name'],
                         'github_digest': item['digest'], 'downloaded_sha256': local})
    if set(files) - {str(item['id']) for item in valid}:
        raise ValueError('Archive ID is missing from this CI run')
    return observed, results


def collect(run_id, revision, archives=None):
    commit = command('git', 'rev-parse', '--verify', '--end-of-options', f'{revision}^{{commit}}')
    git_tree = command('git', 'rev-parse', f'{commit}^{{tree}}')
    if command('git', 'rev-parse', 'HEAD') != commit or command('git', 'status', '--porcelain'):
        raise ValueError('A clean checkout of the exact evidence revision is required')
    subprocess.run(['sha256sum', '--strict', '-c', '../source-222.sha256'],
                   cwd=ROOT / 'docs/spec/2.2.2-tech', check=True, stdout=subprocess.DEVNULL, timeout=20)
    run = api(f'runs/{run_id}')
    expected_run = (commit, 'release-candidate', WORKFLOW, 'completed', 'success')
    actual_run = tuple(run.get(field) for field in ('head_sha', 'head_branch', 'path', 'status', 'conclusion'))
    jobs = api(f'runs/{run_id}/attempts/{run["run_attempt"]}/jobs?per_page=100')['jobs']
    required = {job['name']: job for job in jobs if job['name'] in JOBS}
    artifacts = api(f'runs/{run_id}/artifacts?per_page=100')['artifacts']
    valid = [item for item in artifacts if not item['expired'] and HASH.fullmatch(item.get('digest') or '')]
    blockers = []
    if actual_run != expected_run:
        blockers.append('CI_SHA_BRANCH_WORKFLOW_OR_CONCLUSION_MISMATCH')
    if required.keys() != JOBS or any(j['conclusion'] != 'success' or j['status'] != 'completed'
                                      or j['head_sha'] != commit for j in required.values()):
        blockers.append('REQUIRED_JOBS_MISSING_OR_FAILED')
    if not ARTIFACTS <= {item['name'] for item in valid}:
        blockers.append('REQUIRED_ARTIFACT_DIGEST_MISSING')
    synthetic_ci_ok = not blockers
    # Gate closure needs external provenance. A checked-in self-report cannot satisfy it.
    blockers.extend(['REVIEW_PENDING', 'E0_INDIVIDUAL_DEPENDENCIES_AND_ADR_OPEN',
                     'E1_STAGING_SECURITY_AND_NFR_OPEN'])
    scope_ids, test_ids = requirements()
    artifacts, results = archive_evidence(valid, archives or {})
    evidence = {
        'baseline': BASELINE,
        'baseline_id': '2.2.1 FINAL / 2.2.2-TECH',
        'baseline_sha256': digest('docs/spec/source-222.sha256'),
        'mvp_option': 'A-provisional',
        'stage': 'E1/W1.1 synthetic',
        'scopeIds': scope_ids,
        'requiredTestIds': test_ids,
        'environment': {'profile': 'disposable synthetic PostgreSQL / GitHub Actions',
                        'runner': [j.get('runner_name') for j in required.values()]},
        'ci_head_sha': run['head_sha'],
        'test_results': results,
        'coverage': {},
        'owner_decision': None,
        'n_a_reasons': {},
        'commit': commit,
        'tree': git_tree,
        'lockfile_sha256': digest('next/package-lock.json'),
        'source_manifest_sha256': digest('docs/spec/source-222.sha256'),
        'ci_run_id': run_id,
        'ci_attempt': run['run_attempt'],
        'jobs': [{'id': j['id'], 'name': j['name'], 'conclusion': j['conclusion']} for j in required.values()],
        'artifacts': artifacts,
        'synthetic_ci_ok': synthetic_ci_ok,
        'reviewer_report': None,
        'open_gates': ['G-E0-FOUNDATION', 'G-E1'],
        'blockers': blockers,
    }
    evidence['findings'] = gate_findings(evidence, scope_ids + test_ids)
    return evidence


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_id', type=int)
    parser.add_argument('--revision', default='HEAD')
    parser.add_argument('--require-gate', action='store_true')
    parser.add_argument('--archive', action='append', default=[], metavar='ARTIFACT_ID=FILE')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    files = {}
    for value in args.archive:
        ident, separator, path = value.partition('=')
        if not separator or not ident.isdecimal() or not path or ident in files:
            parser.error('expected unique ARTIFACT_ID=FILE')
        files[ident] = Path(path)
    evidence = collect(args.run_id, args.revision, files)
    if args.output:
        with args.output.open('x', encoding='utf-8') as stream:
            json.dump(evidence, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
    print(json.dumps(evidence, ensure_ascii=False, indent=2))
    raise SystemExit(2 if (args.require_gate and evidence['findings']) or not evidence['synthetic_ci_ok'] else 0)
