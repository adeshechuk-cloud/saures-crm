"""Reject promotion unless evidence agrees with observations from trusted readers."""
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

GATES = ('G-E0-FOUNDATION', 'G-E1', 'G-E2', 'G-E3', 'G-MVP-ACCEPT', 'G-E4', 'G-E5', 'G-E6')
INTENTS = ('technical', 'pilot', 'acceptance', 'production')


@dataclass(frozen=True)
class Observations:
    """Inputs acquired by the collector, never deserialized from a manifest."""
    commit: str
    tree: str
    baseline_sha256: str
    run: int
    attempt: int
    ci_ok: bool
    completed_at: datetime
    artifacts: tuple[tuple[int, str, str | None], ...]
    scopes: tuple[str, ...]
    tests: tuple[str, ...]
    lockfile_sha256: str
    test_report_sha256: str | None


def report_digest(results):
    body = json.dumps(results, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(body.encode('utf-8')).hexdigest()


def gate_findings(evidence, observed: Observations, *, gate='G-E1', intent='technical', now=None):
    findings = []
    now = now or datetime.now(timezone.utc)
    if evidence.get('commit') != observed.commit or evidence.get('ci_head_sha') != observed.commit:
        findings.append('CI_SHA_MISMATCH')
    if evidence.get('tree') != observed.tree:
        findings.append('TREE_SHA_MISMATCH')
    if evidence.get('baseline_sha256') != observed.baseline_sha256:
        findings.append('BASELINE_HASH_MISMATCH')
    if evidence.get('lockfile_sha256') != observed.lockfile_sha256:
        findings.append('LOCKFILE_HASH_MISMATCH')
    if not observed.test_report_sha256:
        findings.append('SUCCESSFUL_TEST_REPORT_UNVERIFIED')
    elif report_digest(evidence.get('test_results', [])) != observed.test_report_sha256:
        findings.append('TEST_REPORT_PROVENANCE_MISMATCH')
    if evidence.get('ci_run_id') != observed.run or evidence.get('ci_attempt') != observed.attempt:
        findings.append('CI_RUN_MISMATCH')
    if not observed.ci_ok or evidence.get('synthetic_ci_ok') is not True:
        findings.append('CI_FAILED_OR_INCOMPLETE')
    if not timedelta(0) <= now - observed.completed_at <= timedelta(days=14):
        findings.append('CI_EVIDENCE_STALE')

    expected = {ident: (remote, downloaded) for ident, remote, downloaded in observed.artifacts}
    archives = evidence.get('artifacts', [])
    actual = {item['id']: (item.get('github_digest'), item.get('downloaded_sha256')) for item in archives}
    if not expected or actual.keys() != expected.keys() or len(actual) != len(archives):
        findings.append('ARTIFACT_MISSING')
    if actual != expected:
        findings.append('ARTIFACT_PROVENANCE_MISMATCH')
    if not expected or any(not local or remote != 'sha256:' + local for remote, local in expected.values()):
        findings.append('ARTIFACT_BYTES_UNVERIFIED')

    if set(evidence.get('scopeIds', [])) != set(observed.scopes):
        findings.append('SCOPE_IDS_MISMATCH')
    if set(evidence.get('requiredTestIds', [])) != set(observed.tests):
        findings.append('REQUIRED_TEST_IDS_MISMATCH')
    coverage = evidence.get('coverage', {})
    required = (*observed.scopes, *observed.tests)
    if any(key not in coverage for key in required):
        findings.append('REQUIRED_TEST_OR_SCOPE_ID_MISSING')
    # The synthetic collector has no authority for normative AT/FR attestations.
    if required:
        findings.append('REQUIRED_EVIDENCE_UNATTESTED')
    if evidence.get('n_a_reasons'):
        findings.append('N_A_AUTHORIZATION_UNVERIFIED')
    if evidence.get('blockers') or evidence.get('review_findings'):
        findings.append('BLOCKERS_OR_FINDINGS_OPEN')

    # No trusted reviewer or owner-decision reader has been onboarded.
    # A claim in JSON does not change this state, even with matching hashes.
    reviewer = evidence.get('reviewer_report') or {}
    if reviewer and reviewer.get('commit') != observed.commit:
        findings.append('REVIEW_STALE')
    findings.append('REVIEW_PROVENANCE_UNVERIFIED' if reviewer else 'REVIEW_PENDING')
    if gate not in GATES or intent not in INTENTS:
        findings.append('GATE_OR_INTENT_UNKNOWN')
    elif gate != GATES[0]:
        findings.append('PRIOR_GATE_CLOSURE_UNVERIFIED')
    if intent != 'technical':
        findings.append('OWNER_DECISION_PROVENANCE_UNVERIFIED' if evidence.get('owner_decision')
                        else 'OWNER_DECISION_REQUIRED')
    return findings
