"""Reject promotion when evidence, independent review or authorization is missing."""


def gate_findings(evidence, required_ids):
    findings = []
    revision = evidence.get('commit')
    if not revision or revision != evidence.get('ci_head_sha'):
        findings.append('CI_SHA_MISMATCH')
    if not evidence.get('synthetic_ci_ok'):
        findings.append('CI_FAILED_OR_INCOMPLETE')
    archives = evidence.get('artifacts', [])
    if not archives or any(not item.get('downloaded_sha256') or
                           item.get('github_digest') != 'sha256:' + item['downloaded_sha256'] for item in archives):
        findings.append('ARTIFACT_BYTES_UNVERIFIED')
    coverage = evidence.get('coverage', {})
    if any(key not in coverage for key in required_ids):
        findings.append('REQUIRED_TEST_OR_SCOPE_ID_MISSING')
    if any(coverage.get(key, {}).get('status') != 'verified'
           or coverage.get(key, {}).get('commit') != revision
           or not coverage.get(key, {}).get('evidence_ref') for key in required_ids):
        findings.append('REQUIRED_EVIDENCE_MISSING_OR_STALE')
    reviewer = evidence.get('reviewer_report') or {}
    if (reviewer.get('commit') != revision or not reviewer.get('independence_verified')
            or reviewer.get('status') != 'approved' or not reviewer.get('evidence_ref')):
        findings.append('REVIEW_PENDING_OR_STALE')
    if evidence.get('blockers'):
        findings.append('BLOCKERS_OPEN')
    decision = evidence.get('owner_decision') or {}
    if decision.get('commit') != revision or not decision.get('verified') or not decision.get('evidence_ref'):
        findings.append('OWNER_DECISION_REQUIRED')
    return findings
