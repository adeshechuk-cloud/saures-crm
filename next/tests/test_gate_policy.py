import copy
import sys
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from gate_policy import Observations, gate_findings, report_digest


class GatePolicy(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 11, tzinfo=timezone.utc)
        self.sha = 'a' * 40
        self.digest = 'b' * 64
        self.results = [{'stage': 'FULL_GATE', 'status': 'PASSED'}]
        self.observed = Observations(
            self.sha, 'c' * 40, 'd' * 64, 42, 1, True, self.now,
            ((1, 'sha256:' + self.digest, self.digest),), ('FR-01-04',), ('AT-01-04',),
            'f' * 64, report_digest(self.results),
        )
        self.sample = {
            'commit': self.sha, 'ci_head_sha': self.sha, 'tree': self.observed.tree,
            'baseline_sha256': self.observed.baseline_sha256, 'ci_run_id': 42, 'ci_attempt': 1,
            'scopeIds': ['FR-01-04'], 'requiredTestIds': ['AT-01-04'],
            'synthetic_ci_ok': True, 'blockers': [],
            'lockfile_sha256': self.observed.lockfile_sha256, 'test_results': self.results,
            'artifacts': [{'id': 1, 'downloaded_sha256': self.digest, 'github_digest': 'sha256:' + self.digest}],
            'coverage': {},
        }

    def check(self, evidence, *, observed=None, **options):
        return gate_findings(evidence, observed or self.observed, now=self.now, **options)

    def test_denials(self):
        cases = {
            'REQUIRED_EVIDENCE_UNATTESTED': lambda e: e.pop('coverage'),
            'CI_SHA_MISMATCH': lambda e: e.update(ci_head_sha='e' * 40),
            'BASELINE_HASH_MISMATCH': lambda e: e.update(baseline_sha256='e' * 64),
            'TREE_SHA_MISMATCH': lambda e: e.update(tree='e' * 40),
            'LOCKFILE_HASH_MISMATCH': lambda e: e.update(lockfile_sha256='e' * 64),
            'TEST_REPORT_PROVENANCE_MISMATCH': lambda e: e['test_results'].clear(),
            'CI_RUN_MISMATCH': lambda e: e.update(ci_attempt=2),
            'REVIEW_STALE': lambda e: e.update(reviewer_report={'commit': 'e' * 40}),
            'REQUIRED_TEST_IDS_MISMATCH': lambda e: e.update(requiredTestIds=[]),
            'SCOPE_IDS_MISMATCH': lambda e: e.update(scopeIds=[]),
            'N_A_AUTHORIZATION_UNVERIFIED': lambda e: e.update(n_a_reasons={'AT-01-04': 'self certification'}),
            'CI_FAILED_OR_INCOMPLETE': lambda e: e.update(synthetic_ci_ok=False),
            'ARTIFACT_MISSING': lambda e: e['artifacts'].clear(),
            'ARTIFACT_PROVENANCE_MISMATCH': lambda e: e['artifacts'][0].update(downloaded_sha256='e' * 64),
            'BLOCKERS_OR_FINDINGS_OPEN': lambda e: e.update(review_findings=['CRITICAL']),
            'REVIEW_PROVENANCE_UNVERIFIED': lambda e: e.update(
                reviewer_report={'commit': self.sha, 'status': 'approved', 'independence_verified': True}),
        }
        for finding, mutate in cases.items():
            with self.subTest(finding=finding):
                evidence = copy.deepcopy(self.sample)
                mutate(evidence)
                self.assertIn(finding, self.check(evidence))

    def test_provenance_and_gate_sequence(self):
        self.assertIn('PRIOR_GATE_CLOSURE_UNVERIFIED', self.check(self.sample))
        self.assertIn('OWNER_DECISION_REQUIRED', self.check(self.sample, intent='production'))
        forged = {**self.sample, 'owner_decision': {'commit': self.sha, 'verified': True, 'manifest_sha256': self.digest}}
        self.assertIn('OWNER_DECISION_PROVENANCE_UNVERIFIED', self.check(forged, intent='production'))
        self.assertIn('CI_FAILED_OR_INCOMPLETE', self.check(self.sample, observed=replace(self.observed, ci_ok=False)))
        self.assertIn('CI_EVIDENCE_STALE', self.check(
            self.sample, observed=replace(self.observed, completed_at=self.now - timedelta(days=15))))
        self.assertIn('ARTIFACT_BYTES_UNVERIFIED', self.check(
            self.sample, observed=replace(self.observed, artifacts=((1, 'sha256:' + self.digest, None),))))


if __name__ == '__main__':
    unittest.main()
