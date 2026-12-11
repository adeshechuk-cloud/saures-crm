import copy
import importlib.util
import unittest
from pathlib import Path

path = Path(__file__).resolve().parents[1] / 'tools/gate_policy.py'
spec = importlib.util.spec_from_file_location('gate_policy', path)
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)


class GatePolicy(unittest.TestCase):
    def test_denials(self):
        required = ('FR-01-04', 'AT-01-04')
        sha = 'a' * 40
        digest = 'b' * 64
        sample = {
            'commit': sha, 'ci_head_sha': sha, 'synthetic_ci_ok': True, 'blockers': [],
            'artifacts': [{'downloaded_sha256': digest, 'github_digest': 'sha256:' + digest}],
            'coverage': {key: {'status': 'verified', 'commit': sha, 'evidence_ref': 'synthetic'} for key in required},
            'reviewer_report': {'commit': sha, 'independence_verified': True,
                                'status': 'approved', 'evidence_ref': 'synthetic'},
            'owner_decision': {'commit': sha, 'verified': True, 'evidence_ref': 'synthetic'},
        }
        self.assertEqual(policy.gate_findings(sample, required), [])
        cases = {
            'REQUIRED_EVIDENCE_MISSING_OR_STALE': lambda e: e['coverage']['FR-01-04'].pop('evidence_ref'),
            'CI_SHA_MISMATCH': lambda e: e.update(ci_head_sha='c' * 40),
            'REVIEW_PENDING_OR_STALE': lambda e: e['reviewer_report'].update(commit='c' * 40),
            'REQUIRED_TEST_OR_SCOPE_ID_MISSING': lambda e: e['coverage'].pop('AT-01-04'),
            'CI_FAILED_OR_INCOMPLETE': lambda e: e.update(synthetic_ci_ok=False),
            'ARTIFACT_BYTES_UNVERIFIED': lambda e: e['artifacts'][0].pop('downloaded_sha256'),
            'BLOCKERS_OPEN': lambda e: e.update(blockers=['CRITICAL']),
            'OWNER_DECISION_REQUIRED': lambda e: e.pop('owner_decision'),
        }
        for finding, mutate in cases.items():
            with self.subTest(finding=finding):
                evidence = copy.deepcopy(sample)
                mutate(evidence)
                self.assertIn(finding, policy.gate_findings(evidence, required))


if __name__ == '__main__':
    unittest.main()
