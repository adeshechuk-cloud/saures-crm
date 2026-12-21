"""Defensive checks for artifact identity and parsing."""
import hashlib
import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))

import candidate_evidence
from candidate_evidence import (
    JOBS, archive_evidence, ci_job_evidence, ci_run_blockers, required_gate_evidence,
    synthetic_bindings, verify_archive_copy,
)


class CiArtifactPaginationTests(unittest.TestCase):
    def collect(self, artifact_count=100, *, include_total=True, page_kind=None, mutate=None, mutate_run=None):
        commit, tree = 'a' * 40, 'b' * 40
        run = {
            'id': 1,
            'repository': {'full_name': candidate_evidence.REPO},
            'head_repository': {'full_name': candidate_evidence.REPO},
            'head_sha': commit, 'head_branch': 'release-candidate',
            'path': candidate_evidence.WORKFLOW, 'status': 'completed', 'conclusion': 'success',
            'run_attempt': 1, 'run_started_at': '2026-01-01T00:00:00Z',
            'updated_at': '2026-01-01T00:01:00Z',
        }
        jobs = [{'id': i, 'name': name, 'head_sha': commit, 'status': 'completed',
                 'conclusion': 'success', 'steps': []}
                for i, name in enumerate(sorted(JOBS), 1)]
        names = sorted(candidate_evidence.ARTIFACTS)
        names += [f'extra-{i}' for i in range(100 - len(names))]
        artifacts = [{'id': i, 'name': name, 'expired': False,
                      'created_at': '2026-01-01T00:00:30Z', 'digest': 'sha256:' + 'c' * 64}
                     for i, name in enumerate(names, 1)]
        artifact_page = {'artifacts': artifacts}
        if include_total:
            artifact_page['total_count'] = artifact_count
        pages = {
            'runs/1': run,
            'runs/1/attempts/1/jobs?per_page=100': {'jobs': jobs, 'total_count': len(jobs)},
            'runs/1/artifacts?per_page=100': artifact_page,
        }
        if mutate_run is not None:
            pages['runs/1'] = mutate_run(run)
        if mutate is not None:
            key = {'jobs': 'runs/1/attempts/1/jobs?per_page=100',
                   'artifacts': 'runs/1/artifacts?per_page=100'}[page_kind]
            pages[key] = mutate(pages[key], page_kind)
        git = {
            ('git', 'rev-parse', '--verify', '--end-of-options', 'HEAD^{commit}'): commit,
            ('git', 'rev-parse', f'{commit}^{{tree}}'): tree,
            ('git', 'rev-parse', 'HEAD'): commit,
            ('git', 'status', '--porcelain'): '',
            ('git', 'ls-files', 'next/tests', 'tests', 'deploy/staging'): '',
        }
        self.api_calls = []
        def observed_api(resource):
            self.api_calls.append(resource)
            return pages[resource]
        with patch.object(candidate_evidence, 'command', side_effect=lambda *args: git[args]), \
                patch.object(candidate_evidence, 'api', side_effect=observed_api), \
                patch.object(candidate_evidence, 'digest', return_value=candidate_evidence.PINNED_BASELINE_HASH), \
                patch.object(candidate_evidence, 'required_gate_evidence', return_value=([], [])), \
                patch.object(candidate_evidence.subprocess, 'run'):
            return candidate_evidence.collect(1, 'HEAD')

    def test_complete_artifact_page_does_not_change_successful_ci_decision(self):
        evidence = self.collect()
        self.assertTrue(evidence['synthetic_ci_ok'])
        self.assertEqual(len(evidence['artifacts']), 100)
        self.assertIn('REVIEW_PENDING', evidence['blockers'])

    def test_exact_repository_identity_is_retained(self):
        evidence = self.collect()
        self.assertEqual(evidence['ci_repository'], candidate_evidence.REPO)
        self.assertTrue(evidence['synthetic_ci_ok'])
        self.assertIn('REVIEW_PENDING', evidence['blockers'])

    def test_untrusted_run_identity_rejected_before_jobs_or_artifacts(self):
        for field in ('id', 'repository', 'head_repository'):
            if field == 'id':
                invalid = (2, True, 1.0, '1', None)
            else:
                invalid = ({'full_name': 'andreydhn-afk/saures-crm'},
                           {'full_name': 'fork-owner/saures-crm'}, {}, None, candidate_evidence.REPO)
            for value in invalid:
                with self.subTest(field=field, value=value):
                    with self.assertRaisesRegex(ValueError, 'Actions run repository or run ID differs'):
                        self.collect(mutate_run=lambda run: dict(run, **{field: value}))
                    self.assertEqual(self.api_calls, ['runs/1'])

    def test_missing_run_identity_rejected_before_jobs_or_artifacts(self):
        for field in ('id', 'repository', 'head_repository'):
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, 'Actions run repository or run ID differs'):
                    self.collect(mutate_run=lambda run: {key: value for key, value in run.items() if key != field})
                self.assertEqual(self.api_calls, ['runs/1'])

    def test_invalid_run_attempt_rejected_before_jobs_or_artifacts(self):
        invalid = (0, -1, True, False, 1.0, '1', None, [], {}, '../artifacts')
        for value in invalid:
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, 'Actions run attempt must be a positive integer'):
                    self.collect(mutate_run=lambda run: dict(run, run_attempt=value))
                self.assertEqual(self.api_calls, ['runs/1'])

    def test_missing_run_attempt_rejected_before_jobs_or_artifacts(self):
        with self.assertRaisesRegex(ValueError, 'Actions run attempt must be a positive integer'):
            self.collect(mutate_run=lambda run: {key: value for key, value in run.items() if key != 'run_attempt'})
        self.assertEqual(self.api_calls, ['runs/1'])

    def test_wrong_commit_branch_or_workflow_rejected_before_jobs_or_artifacts(self):
        for field, invalid in [('head_sha', 'b' * 40), ('head_branch', 'main'), ('path', 'other.yml')]:
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, 'Actions run commit, branch or workflow differs'):
                    self.collect(mutate_run=lambda run: dict(run, **{field: invalid}))
                self.assertEqual(self.api_calls, ['runs/1'])
                with self.assertRaisesRegex(ValueError, 'Actions run commit, branch or workflow differs'):
                    self.collect(mutate_run=lambda run: {key: value for key, value in run.items() if key != field})
                self.assertEqual(self.api_calls, ['runs/1'])

    def test_exact_failed_run_still_records_failure_and_never_qualifies(self):
        evidence = self.collect(mutate_run=lambda run: dict(run, conclusion='failure'))
        self.assertEqual(evidence['ci_attempt'], 1)
        self.assertEqual(evidence['ci_conclusion'], 'failure')
        self.assertFalse(evidence['synthetic_ci_ok'])
        self.assertIn('CI_RUN_FAILED_OR_INCOMPLETE', evidence['blockers'])
        self.assertIn('REVIEW_PENDING', evidence['blockers'])

    def test_missing_artifact_page_cannot_certify_ci_success(self):
        # A further page can contain another required artifact, making the name ambiguous.
        with self.assertRaisesRegex(ValueError, 'complete Actions artifact list'):
            self.collect(artifact_count=101)

    def test_missing_artifact_total_cannot_certify_ci_success(self):
        with self.assertRaisesRegex(ValueError, 'complete Actions artifact list'):
            self.collect(include_total=False)

    @staticmethod
    def sized_page(page, kind, size):
        rows = list(page[kind][:size])
        for i in range(len(rows), size):
            rows.append(dict(page[kind][0], id=i + 1, name=f'extra-{kind}-{i}'))
        return {kind: rows, 'total_count': size}

    def test_exact_complete_pages_at_limit_keep_successful_ci_decision(self):
        evidence = self.collect(page_kind='jobs', mutate=lambda page, kind: self.sized_page(page, kind, 100))
        self.assertTrue(evidence['synthetic_ci_ok'])
        self.assertEqual(len(evidence['jobs']), len(JOBS))
        self.assertEqual(len(evidence['artifacts']), 100)
        self.assertIn('REVIEW_PENDING', evidence['blockers'])

    def test_exact_empty_pages_remain_non_successful_ci_observations(self):
        for kind in ('jobs', 'artifacts'):
            with self.subTest(kind=kind):
                evidence = self.collect(page_kind=kind, mutate=lambda page, kind: self.sized_page(page, kind, 0))
                self.assertFalse(evidence['synthetic_ci_ok'])

    def test_page_counts_require_exact_integer_and_hard_limit(self):
        for kind in ('jobs', 'artifacts'):
            for mode in ('float', 'true', 'false', 'negative', 'missing', 'over_limit'):
                def mutate(page, kind):
                    if mode == 'float':
                        page['total_count'] = float(len(page[kind]))
                    elif mode == 'missing':
                        page.pop('total_count')
                    elif mode == 'negative':
                        page['total_count'] = -1
                    else:
                        size = {'true': 1, 'false': 0, 'over_limit': 101}[mode]
                        page = self.sized_page(page, kind, size)
                        if mode != 'over_limit':
                            page['total_count'] = bool(size)
                    return page
                with self.subTest(kind=kind, mode=mode), self.assertRaisesRegex(ValueError, 'complete Actions .* list'):
                    self.collect(page_kind=kind, mutate=mutate)

    def test_page_rows_must_be_a_list_of_objects(self):
        for kind in ('jobs', 'artifacts'):
            for mode in ('page_not_object', 'rows_not_list', 'row_not_object'):
                def mutate(page, kind):
                    if mode == 'page_not_object':
                        return []
                    if mode == 'rows_not_list':
                        page[kind] = {str(i): row for i, row in enumerate(page[kind])}
                    else:
                        page[kind][-1] = None
                    return page
                with self.subTest(kind=kind, mode=mode), self.assertRaisesRegex(ValueError, 'complete Actions .* list'):
                    self.collect(page_kind=kind, mutate=mutate)

    def test_page_ids_require_unique_positive_integers_before_filtering(self):
        for kind in ('jobs', 'artifacts'):
            for mode in ('duplicate_distinct_names', 'duplicate_filtered', 'missing', 'zero', 'negative', 'bool', 'float', 'str'):
                def mutate(page, kind):
                    rows = page[kind]
                    if mode == 'duplicate_distinct_names':
                        self.assertNotEqual(rows[0]['name'], rows[1]['name'])
                        rows[1]['id'] = rows[0]['id']
                    elif mode == 'duplicate_filtered':
                        # The additional row is irrelevant to the required job or artifact set.
                        # ID uniqueness still applies, even if a row would be excluded later.
                        rows[-1] = dict(rows[0], name='extra-irrelevant', expired=True)
                    elif mode == 'missing':
                        rows[0].pop('id')
                    else:
                        rows[0]['id'] = {'zero': 0, 'negative': -1, 'bool': True, 'float': 1.0, 'str': '1'}[mode]
                    return page
                with self.subTest(kind=kind, mode=mode), self.assertRaisesRegex(ValueError, 'Actions .* ID'):
                    self.collect(page_kind=kind, mutate=mutate)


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
