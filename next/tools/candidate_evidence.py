"""Collect observed CI evidence. Inspection never authorizes promotion."""
import argparse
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


def collect(run_id, revision):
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
    return {
        'baseline': BASELINE,
        'commit': commit,
        'tree': git_tree,
        'lockfile_sha256': digest('next/package-lock.json'),
        'source_manifest_sha256': digest('docs/spec/source-222.sha256'),
        'ci_run_id': run_id,
        'ci_attempt': run['run_attempt'],
        'jobs': [{'id': j['id'], 'name': j['name'], 'conclusion': j['conclusion']} for j in required.values()],
        'artifacts': [{'id': item['id'], 'name': item['name'], 'github_digest': item['digest']}
                      for item in valid],
        'synthetic_ci_ok': synthetic_ci_ok,
        'reviewer_report': None,
        'open_gates': ['G-E0-FOUNDATION', 'G-E1'],
        'blockers': blockers,
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_id', type=int)
    parser.add_argument('--revision', default='HEAD')
    parser.add_argument('--require-gate', action='store_true')
    args = parser.parse_args()
    evidence = collect(args.run_id, args.revision)
    print(json.dumps(evidence, ensure_ascii=False, indent=2))
    raise SystemExit(2 if args.require_gate or not evidence['synthetic_ci_ok'] else 0)
