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
    archive_evidence, ci_run_blockers, required_gate_evidence,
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
