"""Collect observed CI evidence. Inspection never authorizes promotion."""
import argparse
import hashlib
import json
import re
import subprocess
import zipfile
from datetime import datetime
from pathlib import Path

from gate_policy import GATES, INTENTS, Observations, gate_findings, report_digest

ROOT = Path(__file__).resolve().parents[2]
REPO = 'adeshechuk-cloud/saures-crm'
BASELINE = 'b1baad77f2b131219fb73721f49da4419726df3c'
WORKFLOW = '.github/workflows/release-validation.yml'
JOBS = {'local-regression', 'target / core', 'postgres-recovery / backup-restore', 'qualification'}
PINNED_BASELINE_HASH = '3c43445bf04ff6fc2e0de6412a35535dd4ce3be9ed99a4caaf61d680f72bec2a'
ARTIFACTS = {'saures-local-regression-evidence', 'saures-build-gate-evidence', 'saures-qualification-result'}
CI_PAGE_LIMIT = 100
HASH = re.compile(r'sha256:[a-f0-9]{64}')
# CR-2.2-GOV section 4 defines these design conditions independently of E1 FR.
FOUNDATION_CONDITIONS = (
    'baseline', 'W1/FR graph', 'applicable ADR', 'environment structure',
    'Threat Model and ACL', 'applicable E0 decisions', 'blocker register',
)


def command(*args):
    return subprocess.check_output(args, cwd=ROOT, text=True, timeout=30).strip()


def api(resource):
    return json.loads(command('gh', 'api', f'repos/{REPO}/actions/{resource}'))


def digest(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def requirements():
    from openpyxl import load_workbook
    spec = ROOT / 'docs/spec/2.2.2-tech'
    workbook = load_workbook(next(spec.glob('*.xlsx')), read_only=True, data_only=True)
    try:
        table = iter(workbook['FR_SUP'].values)
        headers = next(table)
        scope_ids, test_ids = set(), set()
        for row in table:
            record = dict(zip(headers, row))
            if record['Этап'] == 'E1' and record['MVP'] == 'Да':
                scope_ids.add(record['ID'])
                if record['AT']:
                    test_ids.add(record['AT'])
        for row in list(workbook['DD_OWN'].values)[1:]:
            if row[0] and row[1] == 'E1':
                test_ids.add(row[0])
    finally:
        workbook.close()
    if not scope_ids or not test_ids:
        raise ValueError('Canonical E1 scope is empty')
    return sorted(scope_ids), sorted(test_ids)


def required_gate_evidence(gate):
    if gate == 'G-E0-FOUNDATION':
        return list(FOUNDATION_CONDITIONS), []
    if gate != 'G-E1':
        return [], []
    scope_ids, test_ids = requirements()
    return scope_ids, sorted({*test_ids, 'B01', 'NFR-07', 'NFR-09', 'NFR-10', 'NFR-11', 'NFR-12'})


def read_archive_report(bundle, filename):
    matches = [item for item in bundle.infolist() if Path(item.filename).name == filename]
    if len(matches) != 1 or matches[0].file_size > 1024**2:
        raise ValueError(f'Expected one bounded {filename} in CI archive')
    return json.loads(bundle.read(matches[0]))


def archive_evidence(valid, files, qualification_identity):
    observed = []
    results = []
    available_names = [item['name'] for item in valid if item['name'] in ARTIFACTS]
    if len(set(available_names)) != len(available_names):
        raise ValueError('Ambiguous required artifact name in CI run')
    for item in valid:
        archive = files.get(str(item['id']))
        local = None
        if archive:
            with archive.open('rb') as handle:
                local = hashlib.file_digest(handle, 'sha256').hexdigest()
                if 'sha256:' + local != item['digest']:
                    raise ValueError(f'Artifact digest mismatch: {item["id"]}')
                handle.seek(0)
                with zipfile.ZipFile(handle) as bundle:
                    if item['name'] == 'saures-build-gate-evidence':
                        results = read_archive_report(bundle, 'report.json')
                        if not isinstance(results, list) or any(
                            not isinstance(row, dict)
                            or not isinstance(row.get('stage'), str)
                            or row.get('status') not in {'RUNNING', 'PASSED', 'FAILED'}
                            for row in results
                        ):
                            raise ValueError('Invalid build-gate result structure')
                    if item['name'] == 'saures-qualification-result':
                        report = read_archive_report(bundle, 'qualification.json')
                        if not isinstance(report, dict) or any(
                            type(report.get(key)) is not type(value) or report[key] != value
                            for key, value in qualification_identity.items()
                        ):
                            raise ValueError('Qualification report identity or outcome mismatch')
        observed.append({'id': item['id'], 'name': item['name'],
                         'github_digest': item['digest'], 'downloaded_sha256': local})
    if set(files) - {str(item['id']) for item in valid}:
        raise ValueError('Archive ID is missing from this CI run')
    return observed, results


def verify_archive_copy(manifest_path: Path, archive_dir: Path):
    """Check retained bytes against an existing manifest without relying on Actions retention."""
    payload = manifest_path.read_bytes()
    expected_sidecar = f'{hashlib.sha256(payload).hexdigest()}  {manifest_path.name}'
    sidecar = manifest_path.with_name(manifest_path.name + '.sha256')
    if sidecar.read_text(encoding='utf-8').strip() != expected_sidecar:
        raise ValueError('Manifest sidecar hash mismatch')
    evidence = json.loads(payload)
    if evidence['baseline_sha256'] != PINNED_BASELINE_HASH:
        raise ValueError('Archived manifest baseline mismatch')
    recorded = evidence['artifacts']
    files = {}
    items = []
    for item in recorded:
        ident = item['id']
        digest = item['github_digest']
        if type(ident) is not int or ident <= 0 or str(ident) in files or not HASH.fullmatch(digest):
            raise ValueError('Invalid or duplicate archived artifact identity')
        files[str(ident)] = archive_dir / f'{ident}.zip'
        items.append({'id': ident, 'name': item['name'], 'digest': digest})
    if not ARTIFACTS <= {item['name'] for item in items}:
        raise ValueError('Archived manifest is missing required artifacts')
    identity = {
        'source_commit': evidence['commit'], 'source_tree': evidence['tree'],
        'ci_run_id': evidence['ci_run_id'], 'lockfile_sha256': evidence['lockfile_sha256'],
        'spec_manifest_sha256': PINNED_BASELINE_HASH,
        'synthetic_qualification_passed': evidence['synthetic_ci_ok'],
        'production_release': False, 'baseline_gate_passed': False,
    }
    observed, results = archive_evidence(items, files, identity)
    if observed != recorded or results != evidence['test_results']:
        raise ValueError('Archive observations differ from the retained manifest')
    return len(observed)


def synthetic_bindings(results, target_job):
    """Map observed synthetic evidence to applicable IDs without granting coverage."""
    conclusions = {}
    for row in results:
        if row['status'] != 'RUNNING':
            conclusions.setdefault(row['stage'], []).append(row['status'])
    passed = {stage for stage, statuses in conclusions.items() if statuses == ['PASSED']}
    checks = []
    if 'core-pitr-postgres' in passed:
        checks.append({
            'stage': 'core-pitr-postgres', 'ids': ['FR-33-03', 'AT-33-03', 'NFR-07'],
            'limits': 'Disposable PostgreSQL physical recovery; target NFR-07 remains open.',
        })
    if 'core-lifecycle-postgres' in passed:
        checks.append({
            'stage': 'core-lifecycle-postgres',
            'ids': ['FR-01-09', 'AT-01-09', 'FR-01-10', 'AT-01-10', 'FR-01-11', 'AT-01-11'],
            'limits': 'Synthetic worker and fault coverage; target operational acceptance remains open.',
        })
    if 'auth-challenges' in passed:
        checks.append({
            'stage': 'auth-challenges',
            'ids': [f'{kind}-03-{n:02}' for n in (2, 3, 4, 5, 6, 9) for kind in ('FR', 'AT')],
            'limits': 'Opt-in synthetic employee Auth and mock delivery; operational acceptance remains open.',
        })
    if 'staff-auth-live' in passed:
        checks.append({
            'stage': 'staff-auth-live',
            'ids': ['FR-03-03', 'AT-03-03', 'FR-03-05', 'AT-03-05', 'FR-03-07', 'AT-03-07',
                    'FR-03-09', 'AT-03-09'],
            'limits': 'Chromium, NestJS and disposable PostgreSQL; only reset delivery is synthetic.',
        })
    if 'order-acl-smoke' in passed:
        checks.append({
            'stage': 'order-acl-smoke', 'ids': ['FR-32-02', 'AT-32-02', 'FR-32-03', 'AT-32-03'],
            'limits': 'Synthetic order scope and bounded export; owner-approved production ACL remains open.',
        })
    if 'core-inbox-postgres' in passed:
        checks.append({
            'stage': 'core-inbox-postgres',
            'ids': ['FR-28-12', 'AT-28-12', 'FR-28-14', 'AT-28-14'],
            'limits': 'Disposable PostgreSQL fixture; live connector, scheduler and operator acceptance remain open.',
        })
    if 'integration-foundation-postgres' in passed:
        checks.append({
            'stage': 'integration-foundation-postgres',
            'ids': ['FR-28-02', 'AT-28-02', 'FR-28-12', 'AT-28-12', 'FR-28-14', 'AT-28-14',
                    'FR-32-05', 'AT-32-05'],
            'limits': 'Disposable database with scoped roles and synthetic credentials; approved providers remain open.',
        })
    if 'storage-restore-postgres' in passed:
        checks.append({
            'stage': 'storage-restore-postgres',
            'ids': ['FR-32-09', 'AT-32-09', 'FR-33-04', 'AT-33-04', 'SUP-03'],
            'limits': 'Disposable databases and filesystem object fixture; provider and target NFR-07 remain open.',
        })
    if 'synthetic-transfer-postgres' in passed:
        checks.append({
            'stage': 'synthetic-transfer-postgres',
            'ids': ['FR-01-08', 'AT-01-08', 'FR-04-09', 'AT-04-09'],
            'limits': 'One disposable task owner and Core outbox; the rollback and repeat checks cover this owner only, while live domain owners and endpoint remain open.',
        })
    if 'request-transfer-worker-postgres' in passed:
        checks.append({
            'stage': 'request-transfer-worker-postgres',
            'ids': ['FR-04-09', 'AT-04-09', 'FR-34-09', 'AT-34-09'],
            'limits': 'Loopback HTTP, real Prisma/PostgreSQL and Core worker with a disposable task owner; NestJS endpoint, production RBAC, external transport and target trace storage remain open.',
        })
    if 'synthetic-administration-postgres' in passed:
        checks.append({
            'stage': 'synthetic-administration-postgres',
            'ids': ['FR-31-04', 'AT-31-04', 'FR-31-09', 'AT-31-09', 'FR-31-10', 'AT-31-10'],
            'limits': 'Disposable database, synthetic session scope, CAS and audit; API admission remains open.',
        })
    if 'synthetic-incident-postgres' in passed:
        checks.append({
            'stage': 'synthetic-incident-postgres',
            'ids': ['FR-32-12', 'AT-32-12'],
            'limits': 'Disposable Prisma/PostgreSQL incident store, synthetic ACL and notification intent; production authorization, evidence storage and operational exercise remain open.',
        })
    if 'staging-monitor-alerts' in passed:
        checks.append({
            'stage': 'staging-monitor-alerts',
            'ids': ['FR-34-04', 'AT-34-04', 'FR-34-07', 'AT-34-07', 'FR-34-10', 'AT-34-10'],
            'limits': 'Local alert transitions over synthetic measurements; target incident response remains open.',
        })
    if 'isolation-smoke' in passed:
        checks.append({
            'stage': 'isolation-smoke', 'ids': ['FR-32-02', 'AT-32-02', 'FR-32-03', 'AT-32-03'],
            'limits': 'Pilot ACL cases; full policy matrix and export acceptance remain open.',
        })
    for step in target_job.get('steps', []):
        if (step.get('name') == 'Rehearse closed staging on an ephemeral runner'
                and step.get('conclusion') == 'success'):
            checks.append({
                'step': step['name'], 'ids': ['FR-01-01', 'AT-01-01', 'FR-01-03', 'AT-01-03', 'B01'],
                'limits': 'Ephemeral Docker host with synthetic data; target B01 remains open.',
            })
    return checks


def ci_run_blockers(run, commit):
    """Keep provenance mismatches distinct from a correctly bound failed run."""
    blockers = []
    identity = (run.get('head_sha'), run.get('head_branch'), run.get('path'))
    if identity != (commit, 'release-candidate', WORKFLOW):
        blockers.append('CI_IDENTITY_MISMATCH')
    if run.get('status') != 'completed' or run.get('conclusion') != 'success':
        blockers.append('CI_RUN_FAILED_OR_INCOMPLETE')
    return blockers


def required_ci_jobs(jobs):
    """Select only unambiguous required jobs from the observed attempt."""
    candidates = {name: [] for name in sorted(JOBS)}
    for job in jobs:
        if job.get('name') in candidates:
            candidates[job['name']].append(job)
    required = {name: rows[0] for name, rows in candidates.items() if len(rows) == 1}
    ambiguous = [name for name, rows in candidates.items() if len(rows) > 1]
    return required, ambiguous


def job_execution(job):
    """Describe the observed Actions metadata without inferring the cause."""
    steps = job.get('steps')
    count = len(steps) if isinstance(steps, list) else None
    runner_id = job.get('runner_id')
    runner_name = job.get('runner_name')
    status = job.get('status')
    conclusion = job.get('conclusion')
    if status != 'completed':
        state = 'unfinished'
    elif count == 0 and type(runner_id) is int and runner_id == 0 and runner_name == '' and conclusion == 'failure':
        state = 'failed_before_steps_without_runner'
    elif count:
        state = 'steps_reported'
    else:
        state = 'no_step_evidence'
    return {'state': state, 'step_count': count}


def ci_job_evidence(jobs, commit):
    required, ambiguous = required_ci_jobs(jobs)
    blockers = []
    if ambiguous:
        blockers.append('REQUIRED_JOBS_AMBIGUOUS')
    if required.keys() != JOBS or any(j.get('conclusion') != 'success' or j.get('status') != 'completed'
                                      or j.get('head_sha') != commit for j in required.values()):
        blockers.append('REQUIRED_JOBS_MISSING_OR_FAILED')
    records = [{'id': j['id'], 'name': name, 'head_sha': j.get('head_sha'),
                'status': j.get('status'), 'conclusion': j.get('conclusion'), **job_execution(j)} for name, j in required.items()]
    if any(row['state'] == 'failed_before_steps_without_runner'
           and required[row['name']].get('head_sha') == commit for row in records):
        blockers.append('REQUIRED_JOB_FAILED_BEFORE_STEPS_WITHOUT_RUNNER')
    return required, ambiguous, records, blockers


def complete_ci_page(page, kind):
    """Reject incomplete or structurally ambiguous observations before filtering."""
    total = page.get('total_count') if isinstance(page, dict) else None
    rows = page.get(f'{kind}s') if isinstance(page, dict) else None
    if (type(total) is not int or not 0 <= total <= CI_PAGE_LIMIT
            or not isinstance(rows, list) or len(rows) != total
            or any(not isinstance(row, dict) for row in rows)):
        raise ValueError(f'The complete Actions {kind} list is required to record evidence')
    seen = set()
    for row in rows:
        ident = row.get('id')
        if type(ident) is not int or ident <= 0 or ident in seen:
            raise ValueError(f'Invalid or duplicate Actions {kind} ID')
        seen.add(ident)
    return rows


def require_ci_repository(run, run_id):
    """Reject wrong repository, fork, run ID and malformed provenance before paging."""
    origin = run.get('repository') if isinstance(run, dict) else None
    head = run.get('head_repository') if isinstance(run, dict) else None
    ident = run.get('id') if isinstance(run, dict) else None
    if (type(run_id) is not int or run_id <= 0 or type(ident) is not int or ident != run_id
            or not isinstance(origin, dict) or origin.get('full_name') != REPO
            or not isinstance(head, dict) or head.get('full_name') != REPO):
        raise ValueError('Actions run repository or run ID differs')


def collect(run_id, revision, archives=None, *, gate="G-E1", intent="technical"):
    commit = command('git', 'rev-parse', '--verify', '--end-of-options', f'{revision}^{{commit}}')
    git_tree = command('git', 'rev-parse', f'{commit}^{{tree}}')
    if command('git', 'rev-parse', 'HEAD') != commit or command('git', 'status', '--porcelain'):
        raise ValueError('A clean checkout of the exact evidence revision is required')
    subprocess.run(['sha256sum', '--strict', '-c', '../source-222.sha256'],
                   cwd=ROOT / 'docs/spec/2.2.2-tech', check=True, stdout=subprocess.DEVNULL, timeout=20)
    if digest('docs/spec/source-222.sha256') != PINNED_BASELINE_HASH:
        raise ValueError('Specification manifest differs from the pinned baseline')
    run = api(f'runs/{run_id}')
    require_ci_repository(run, run_id)
    attempt = run.get('run_attempt')
    if type(attempt) is not int or attempt <= 0:
        raise ValueError('Actions run attempt must be a positive integer')
    run_blockers = ci_run_blockers(run, commit)
    if 'CI_IDENTITY_MISMATCH' in run_blockers:
        raise ValueError('Actions run commit, branch or workflow differs')
    job_page = api(f'runs/{run_id}/attempts/{attempt}/jobs?per_page={CI_PAGE_LIMIT}')
    jobs = complete_ci_page(job_page, 'job')
    required, ambiguous, job_records, job_blockers = ci_job_evidence(jobs, commit)
    artifact_page = api(f'runs/{run_id}/artifacts?per_page={CI_PAGE_LIMIT}')
    artifacts = complete_ci_page(artifact_page, 'artifact')
    valid = [item for item in artifacts if not item['expired']
             and item['created_at'] >= run['run_started_at']
             and HASH.fullmatch(item.get('digest') or '')]
    blockers = run_blockers + job_blockers
    if not ARTIFACTS <= {item['name'] for item in valid}:
        blockers.append('REQUIRED_ARTIFACT_DIGEST_MISSING')
    synthetic_ci_ok = not blockers
    # Gate closure needs external provenance. A checked-in self-report cannot satisfy it.
    blockers.extend(['REVIEW_PENDING', 'E0_INDIVIDUAL_DEPENDENCIES_AND_ADR_OPEN'])
    if gate != 'G-E0-FOUNDATION':
        blockers.append('E1_STAGING_SECURITY_AND_NFR_OPEN')
    if gate not in {'G-E0-FOUNDATION', 'G-E1'}:
        blockers.append('REQUESTED_GATE_SCOPE_NOT_EVALUATED')
    scope_ids, test_ids = required_gate_evidence(gate)
    lockfile_hash = digest('next/package-lock.json')
    qualification_identity = {
        'source_commit': commit, 'source_tree': git_tree, 'ci_run_id': run_id,
        'lockfile_sha256': lockfile_hash, 'spec_manifest_sha256': PINNED_BASELINE_HASH,
        'synthetic_qualification_passed': synthetic_ci_ok, 'production_release': False,
        'baseline_gate_passed': False,
    }
    artifacts, results = archive_evidence(valid, archives or {}, qualification_identity)
    successful_report = any(r.get('stage') == 'FULL_GATE' and r.get('status') == 'PASSED' for r in results)
    successful_report &= not any(r.get('status') == 'FAILED' for r in results)
    verification_paths = {
        WORKFLOW, '.github/workflows/target-core-pilot.yml',
        '.github/workflows/pilot-backup-restore.yml', 'next/tools/build_gate.py',
        'next/tools/gate_policy.py', 'next/tools/candidate_evidence.py',
        'next/tools/spec_trace.py', 'next/tools/supply_chain.py', 'next/tools/supply_chain_scan.sh',
    }
    verification_paths.update(command('git', 'ls-files', 'next/tests', 'tests', 'deploy/staging').splitlines())
    verification_files = {path: digest(path) for path in sorted(verification_paths)}
    controls_hash = report_digest(verification_files)
    observed = Observations(
        commit, git_tree, PINNED_BASELINE_HASH, run_id, run['run_attempt'], synthetic_ci_ok,
        datetime.fromisoformat(run['updated_at'].replace('Z', '+00:00')),
        tuple((a['id'], a['github_digest'], a['downloaded_sha256']) for a in artifacts),
        tuple(scope_ids), tuple(test_ids), lockfile_hash,
        report_digest(results) if successful_report else None, controls_hash,
    )
    evidence = {
        'baseline': BASELINE,
        'baseline_id': '2.2.1 FINAL / 2.2.2-TECH',
        'baseline_sha256': digest('docs/spec/source-222.sha256'),
        'mvp_option': 'A-provisional',
        'stage': 'E1/W1.1 synthetic',
        'requested_gate': gate,
        'intent': intent,
        'scopeIds': scope_ids,
        'requiredTestIds': test_ids,
        'environment': {'profile': 'disposable synthetic PostgreSQL / GitHub Actions',
                        'runner': [j.get('runner_name') for j in required.values()]},
        'ci_head_sha': run['head_sha'],
        'test_results': results,
        'observed_synthetic_bindings': synthetic_bindings(results, required.get('target / core', {})),
        'coverage': {},
        'owner_decision': None,
        'n_a_reasons': {},
        'commit': commit,
        'tree': git_tree,
        'lockfile_sha256': lockfile_hash,
        'source_manifest_sha256': digest('docs/spec/source-222.sha256'),
        'ci_run_id': run_id,
        'ci_repository': REPO,
        'ci_attempt': run['run_attempt'],
        'ci_status': run.get('status'),
        'ci_conclusion': run.get('conclusion'),
        'candidate_verification_files': verification_files,
        'controls_sha256': controls_hash,
        'jobs': job_records,
        'ambiguous_required_jobs': ambiguous,
        'artifacts': artifacts,
        'synthetic_ci_ok': synthetic_ci_ok,
        'reviewer_report': None,
        'open_gates': ['G-E0-FOUNDATION', 'G-E1'],
        'blockers': blockers,
    }
    evidence['findings'] = gate_findings(evidence, observed, gate=gate, intent=intent)
    return evidence


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_id', type=int, nargs='?')
    parser.add_argument('--verify-archive-copy', nargs=2, type=Path, metavar=('MANIFEST', 'ZIP_DIRECTORY'))
    parser.add_argument('--revision', default='HEAD')
    parser.add_argument('--require-gate', action='store_true')
    parser.add_argument('--gate', choices=GATES, default='G-E1')
    parser.add_argument('--intent', choices=INTENTS, default='technical')
    parser.add_argument('--archive', action='append', default=[], metavar='ARTIFACT_ID=FILE')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.verify_archive_copy:
        if args.run_id is not None or args.archive or args.output or args.require_gate:
            parser.error('offline archive verification must be used on its own')
        count = verify_archive_copy(*args.verify_archive_copy)
        print(f'{count} archived ZIPs match the retained manifest')
        raise SystemExit(0)
    if args.run_id is None:
        parser.error('run_id is required for live collection')
    files = {}
    for value in args.archive:
        ident, separator, path = value.partition('=')
        if not separator or not ident.isdecimal() or not path or ident in files:
            parser.error('expected unique ARTIFACT_ID=FILE')
        files[ident] = Path(path)
    evidence = collect(args.run_id, args.revision, files, gate=args.gate, intent=args.intent)
    serialized = json.dumps(evidence, ensure_ascii=False, indent=2) + '\n'
    if args.output:
        payload = serialized.encode('utf-8')
        with args.output.open('xb') as stream:
            stream.write(payload)
        with args.output.with_name(args.output.name + '.sha256').open('x', encoding='utf-8') as stream:
            stream.write(f'{hashlib.sha256(payload).hexdigest()}  {args.output.name}\n')
    print(serialized, end='')
    raise SystemExit(2 if (args.require_gate and evidence['findings']) or not evidence['synthetic_ci_ok'] else 0)
