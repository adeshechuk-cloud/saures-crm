import copy
import hashlib
import json
import sys
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from gate_policy import GATES, Observations, TrustedAttestation, gate_findings, report_digest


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
            'REQUIRED_TEST_OR_SCOPE_ID_MISSING': lambda e: e.update(coverage={'FR-01-04': 'evidence'}),
            'SELF_OR_NONINDEPENDENT_REVIEW': lambda e: e.update(reviewer_report={'status': 'SELF_REVIEW'}),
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

    def trusted_fixture(self, gate=GATES[0], intent='technical', owner_grant=None):
        controls = report_digest({'workflow': self.digest, 'tests': self.digest, 'policy': self.digest})
        evidence = {**self.sample, 'requested_gate': gate, 'intent': intent, 'controls_sha256': controls,
                    'coverage': {'FR-01-04': 'report-a', 'AT-01-04': 'report-b'},
                    'reviewer_report': {'commit': self.sha, 'kind': 'INDEPENDENT',
                                        'reviewed_at': self.now.isoformat(), 'report_sha256': self.digest}}
        if owner_grant:
            evidence['owner_decision'] = {'decision_id': owner_grant[2]}
        payload = json.dumps(evidence).encode('utf-8')
        attest = TrustedAttestation(
            hashlib.sha256(payload).hexdigest(), self.sha, controls, 'INDEPENDENT',
            frozenset(evidence['coverage']), GATES[:GATES.index(gate)], owner_grant,
        )
        return evidence, replace(self.observed, controls_sha256=controls), payload, attest

    def test_trusted_positive_fixture_is_bound_to_technical_intent(self):
        evidence, observed, payload, attest = self.trusted_fixture()
        options = dict(observed=observed, manifest_bytes=payload, attestation=attest, gate=GATES[0])
        self.assertEqual(self.check(evidence, **options), [])
        for intent in ('pilot', 'acceptance', 'production'):
            with self.subTest(intent=intent):
                self.assertIn('REQUEST_BINDING_MISMATCH', self.check(evidence, **options, intent=intent))

    def test_detached_manifest_cannot_be_reserialized_or_changed(self):
        evidence, observed, payload, attest = self.trusted_fixture()
        for bad_payload in [payload + b'\n', b'', b'{bad-json}', b'{"commit":false,' + payload[1:], None]:
            with self.subTest(payload=bad_payload):
                self.assertIn('MANIFEST_HASH_MISMATCH', self.check(
                    evidence, observed=observed, manifest_bytes=bad_payload, attestation=attest, gate=GATES[0]))
        changed = {**evidence, 'owner_decision': {'owner': 'Андрей', 'approved': True}}
        self.assertIn('MANIFEST_HASH_MISMATCH', self.check(
            changed, observed=observed, manifest_bytes=payload, attestation=attest, gate=GATES[0]))

    def test_controls_and_review_must_match_external_observation(self):
        evidence, observed, payload, attest = self.trusted_fixture()
        for component in ('workflow', 'tests', 'policy'):
            with self.subTest(component=component):
                controls = {'workflow': self.digest, 'tests': self.digest, 'policy': self.digest}
                controls[component] = 'a' * 64
                self.assertIn('CONTROL_PROVENANCE_MISMATCH', self.check(
                    evidence, observed=replace(observed, controls_sha256=report_digest(controls)),
                    manifest_bytes=payload, attestation=attest, gate=GATES[0]))
        for field, value, finding in [
            ('commit', '1' * 40, 'REVIEW_STALE'),
            ('reviewer_kind', 'SELF_REVIEW', 'SELF_OR_NONINDEPENDENT_REVIEW'),
            ('attested_ids', frozenset({'FR-01-04'}), 'REQUIRED_EVIDENCE_UNATTESTED'),
        ]:
            with self.subTest(field=field):
                self.assertIn(finding, self.check(
                    evidence, observed=observed, manifest_bytes=payload,
                    attestation=replace(attest, **{field: value}), gate=GATES[0]))

    def test_owner_authorization_and_gate_order_are_independent(self):
        gate = 'G-MVP-ACCEPT'
        evidence, observed, payload, attest = self.trusted_fixture(gate, 'acceptance', (gate, 'acceptance', 'fixture-1'))
        options = dict(observed=observed, manifest_bytes=payload, gate=gate, intent='acceptance')
        self.assertEqual(self.check(evidence, **options, attestation=attest), [])
        self.assertIn('OWNER_DECISION_PROVENANCE_UNVERIFIED', self.check(
            evidence, **options, attestation=replace(attest, owner_grant=(gate, 'pilot', 'fixture-1'))))
        self.assertIn('PRIOR_GATE_CLOSURE_UNVERIFIED', self.check(
            evidence, **options, attestation=replace(attest, closed_prior_gates=tuple(reversed(GATES[:4])))))

    def test_untrusted_attestation_fields_do_not_authorize(self):
        evidence, observed, payload, attest = self.trusted_fixture()
        evidence.update(controls_sha256=attest.controls_sha256, manifest_sha256=attest.manifest_sha256,
                        reviewer_report={'commit': self.sha, 'kind': 'INDEPENDENT'}, trusted_attestation=True)
        self.assertIn('REVIEW_PROVENANCE_UNVERIFIED', self.check(
            evidence, observed=observed, manifest_bytes=payload, gate=GATES[0]))
        self.assertIn('REVIEW_PENDING', self.check(self.sample, gate=GATES[0]))
        self.assertIn('SUCCESSFUL_TEST_REPORT_UNVERIFIED', self.check(
            self.sample, observed=replace(self.observed, test_report_sha256=None)))


if __name__ == '__main__':
    unittest.main()
