"""Defensive checks for artifact identity and parsing."""
import hashlib
import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))

from candidate_evidence import (
    JOBS, archive_evidence, ci_job_evidence, ci_run_blockers, required_gate_evidence,
    synthetic_bindings, verify_archive_copy,
)


class CiRunIdentityTests(unittest.TestCase):
    def test_exact_identity_failed_run_is_not_mislabeled_as_mismatch(self):
        run = {
            'head_sha': 'abc123', 'head_branch': 'release-candidate',
            'path': '.github/workflows/release-validation.yml',
            'status': 'completed', 'conclusion': 'failure',
        }
        self.assertEqual(ci_run_blockers(run, 'abc123'), ['CI_RUN_FAILED_OR_INCOMPLETE'])

    def test_identity_mismatch_and_incomplete_run_are_reported_separately(self):
        run = {
            'head_sha': 'other', 'head_branch': 'main', 'path': 'wrong.yml',
            'status': 'in_progress', 'conclusion': None,
        }
        self.assertEqual(ci_run_blockers(run, 'abc123'), [
            'CI_IDENTITY_MISMATCH', 'CI_RUN_FAILED_OR_INCOMPLETE',
        ])

    def test_exact_successful_run_has_no_run_blocker(self):
        run = {
            'head_sha': 'abc123', 'head_branch': 'release-candidate',
            'path': '.github/workflows/release-validation.yml',
            'status': 'completed', 'conclusion': 'success',
        }
        self.assertEqual(ci_run_blockers(run, 'abc123'), [])


class CiJobEvidenceTests(unittest.TestCase):
    def jobs(self):
        return [
            {'name': name, 'id': i, 'head_sha': 'exact', 'status': 'completed', 'conclusion': 'success',
             'runner_id': 1, 'runner_name': 'fixture', 'steps': [{'name': 'Check', 'conclusion': 'success'}]}
            for i, name in enumerate(sorted(JOBS), 1)
        ]

    def test_exact_success_keeps_existing_ci_decision(self):
        _, ambiguous, records, blockers = ci_job_evidence(self.jobs(), 'exact')
        self.assertEqual(ambiguous, [])
        self.assertEqual(blockers, [])
        self.assertTrue(all(row['state'] == 'steps_reported' and row['step_count'] == 1 for row in records))

    def test_zero_steps_with_explicitly_unassigned_runner_is_distinguished(self):
        jobs = self.jobs()
        jobs[0].update(conclusion='failure', runner_id=0, runner_name='', steps=[])
        _, _, records, blockers = ci_job_evidence(jobs, 'exact')
        self.assertEqual(records[0]['state'], 'failed_before_steps_without_runner')
        self.assertEqual(records[0]['step_count'], 0)
        self.assertIn('REQUIRED_JOBS_MISSING_OR_FAILED', blockers)
        self.assertIn('REQUIRED_JOB_FAILED_BEFORE_STEPS_WITHOUT_RUNNER', blockers)
        _, _, _, other_sha = ci_job_evidence(jobs, 'other')
        self.assertNotIn('REQUIRED_JOB_FAILED_BEFORE_STEPS_WITHOUT_RUNNER', other_sha)

    def test_failure_after_reported_steps_is_not_a_zero_step_failure(self):
        jobs = self.jobs()
        jobs[0].update(conclusion='failure', steps=[{'name': 'Check', 'conclusion': 'failure'}])
        _, _, records, blockers = ci_job_evidence(jobs, 'exact')
        self.assertEqual(records[0]['state'], 'steps_reported')
        self.assertEqual(blockers, ['REQUIRED_JOBS_MISSING_OR_FAILED'])

    def test_missing_metadata_and_pending_jobs_do_not_claim_no_runner(self):
        jobs = self.jobs()
        jobs[0].update(conclusion='failure', runner_id=None, runner_name=None, steps=None)
        jobs[1].update(status='queued', conclusion=None, runner_id=0, runner_name='', steps=[])
        _, _, records, blockers = ci_job_evidence(jobs, 'exact')
        self.assertEqual(records[0]['state'], 'no_step_evidence')
        self.assertIsNone(records[0]['step_count'])
        self.assertEqual(records[1]['state'], 'unfinished')
        self.assertEqual(blockers, ['REQUIRED_JOBS_MISSING_OR_FAILED'])

    def test_duplicate_required_name_cannot_be_hidden_by_later_success(self):
        jobs = self.jobs()
        name = jobs[0]['name']
        jobs.insert(0, dict(jobs[0], id=999, conclusion='failure'))
        required, ambiguous, records, blockers = ci_job_evidence(jobs, 'exact')
        self.assertNotIn(name, required)
        self.assertEqual(ambiguous, [name])
        self.assertNotIn(name, {row['name'] for row in records})
        self.assertIn('REQUIRED_JOBS_AMBIGUOUS', blockers)
        self.assertIn('REQUIRED_JOBS_MISSING_OR_FAILED', blockers)


class ArchiveEvidenceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'ci.zip'
        self.identity = {'source_commit': 'expected', 'production_release': False}

    def collect(self, name, entries, *, digest=None, duplicate=False):
        with zipfile.ZipFile(self.path, 'w') as archive:
            for filename, record in entries:
                archive.writestr(filename, json.dumps(record))
        artifact = {'id': 1, 'name': name, 'digest': digest or
                    'sha256:' + hashlib.sha256(self.path.read_bytes()).hexdigest()}
        records = [artifact, dict(artifact, id=2)] if duplicate else [artifact]
        return archive_evidence(records, {'1': self.path}, self.identity)

    def test_retained_release_archives_and_tamper(self):
        qualification = Path(__file__).resolve().parents[2] / 'docs/current-qualification'
        manifest = qualification / 'evidence-085912b.json'
        archives = qualification / 'archives/085912b'
        self.assertEqual(verify_archive_copy(manifest, archives), 4)
        self.assertEqual(verify_archive_copy(qualification / 'evidence-085912b-e0.json', archives), 4)
        copied = self.path.parent / 'archives'
        shutil.copytree(archives, copied)
        item = next(copied.glob('*.zip'))
        with item.open('ab') as handle:
            handle.write(b'tampered')
        with self.assertRaisesRegex(ValueError, 'digest mismatch'):
            verify_archive_copy(manifest, copied)

    def test_synthetic_bindings_require_observed_success(self):
        failed = {'steps': [{'name': 'Rehearse closed staging on an ephemeral runner',
                            'conclusion': 'failure'}]}
        self.assertEqual(synthetic_bindings([{'stage': 'core-pitr-postgres', 'status': 'FAILED'}],
                                            failed), [])
        success = {'steps': [{'name': 'Rehearse closed staging on an ephemeral runner',
                             'conclusion': 'success'}]}
        bindings = synthetic_bindings([{'stage': 'core-pitr-postgres', 'status': 'PASSED'}], success)
        self.assertEqual([entry['ids'][-1] for entry in bindings], ['NFR-07', 'B01'])
        self.assertTrue(all('remains open' in entry['limits'] for entry in bindings))

    def test_transfer_outbox_evidence_binds_atomic_event_requirement(self):
        result = synthetic_bindings([
            {'stage': 'synthetic-transfer-postgres', 'status': 'RUNNING'},
            {'stage': 'synthetic-transfer-postgres', 'status': 'PASSED'},
        ], {})
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['ids'], ['FR-01-08', 'AT-01-08', 'FR-04-09', 'AT-04-09'])
        self.assertIn('One disposable task owner', result[0]['limits'])

    def test_synthetic_bindings_reject_ambiguous_conclusions(self):
        stage = 'core-pitr-postgres'
        for statuses in [('PASSED', 'FAILED'), ('FAILED', 'PASSED'), ('PASSED', 'PASSED')]:
            with self.subTest(statuses=statuses):
                self.assertEqual(synthetic_bindings(
                    [{'stage': stage, 'status': status} for status in ('RUNNING', *statuses)], {},
                ), [])
        self.assertEqual(len(synthetic_bindings(
            [{'stage': stage, 'status': status} for status in ('RUNNING', 'PASSED')], {},
        )), 1)

    def test_incident_binding_requires_unambiguous_success(self):
        stage = 'synthetic-incident-postgres'
        for statuses in [(), ('RUNNING',), ('FAILED',), ('PASSED', 'FAILED'), ('PASSED', 'PASSED')]:
            with self.subTest(statuses=statuses):
                self.assertEqual(synthetic_bindings(
                    [{'stage': stage, 'status': status} for status in statuses], {},
                ), [])
        bindings = synthetic_bindings(
            [{'stage': stage, 'status': status} for status in ('RUNNING', 'PASSED')], {},
        )
        self.assertEqual(len(bindings), 1)
        self.assertEqual(bindings[0]['ids'], ['FR-32-12', 'AT-32-12'])
        self.assertIn('remain open', bindings[0]['limits'])

    def test_foundation_uses_design_conditions_without_e1_scope(self):
        scope, tests = required_gate_evidence('G-E0-FOUNDATION')
        self.assertIn('Threat Model and ACL', scope)
        self.assertIn('applicable E0 decisions', scope)
        self.assertFalse(any(item.startswith('FR-') for item in scope))
        self.assertEqual(tests, [])
        self.assertEqual(required_gate_evidence('G-E2'), ([], []))

    def test_bound_qualification_report(self):
        name = 'saures-qualification-result'
        observed, results = self.collect(name, [('qualification.json', self.identity)])
        self.assertEqual(len(observed), 1)
        self.assertEqual(results, [])
        for field, value in [('source_commit', 'different'), ('production_release', True)]:
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'identity'):
                self.collect(name, [('qualification.json', dict(self.identity, **{field: value}))])

    def test_archive_digest_and_uniqueness(self):
        name = 'saures-build-gate-evidence'
        report = [{'stage': 'FULL_GATE', 'status': 'PASSED'}]
        entries = [('run/report.json', report)]
        self.assertEqual(self.collect(name, entries)[1], report)
        with self.assertRaisesRegex(ValueError, 'digest mismatch'):
            self.collect(name, entries, digest='sha256:' + '0' * 64)
        with self.assertRaisesRegex(ValueError, 'Ambiguous'):
            self.collect(name, entries, duplicate=True)
        with self.assertRaisesRegex(ValueError, 'one bounded'):
            self.collect(name, entries + [('other/report.json', report)])
        with self.assertRaisesRegex(ValueError, 'structure'):
            self.collect(name, [('run/report.json', {'stage': 'FULL_GATE'})])


if __name__ == '__main__':
    unittest.main()
