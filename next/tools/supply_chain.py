"""Collect reproducible candidate supply-chain evidence without uploading secrets."""
import argparse
import base64
import hashlib
import json
from io import BytesIO
import re
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path


CRITICAL_TRANSITIVES = ('fflate', 'multer', 'busboy', 'streamsearch', 'express', 'path-to-regexp')
PERMISSIVE = {'MIT', 'Apache-2.0', 'ISC', 'BSD-2-Clause', 'BSD-3-Clause', '0BSD'}
MANIFEST = re.compile(r'docs/current-qualification/evidence-[0-9a-f]{7}(?:-e0)?\.json')
HASH_LINE = re.compile(r'\s*"([^"\n]+)": "([a-f0-9]{64})",?')
# The tracked npm v3 lock uses registry packages at ordinary node_modules paths.
# Aliases, workspace/file links and noncanonical sources require an explicit policy change.
NPM_NAME = r'(?:@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*'
NPM_LOCATION = re.compile(rf'node_modules/{NPM_NAME}(?:/node_modules/{NPM_NAME})*')
NPM_NUM = r'(?:0|[1-9][0-9]{0,8})'
NPM_PRE_ID = r'(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)'
NPM_FULL = (rf'{NPM_NUM}\.{NPM_NUM}\.{NPM_NUM}'
            rf'(?:-{NPM_PRE_ID}(?:\.{NPM_PRE_ID})*)?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?')
NPM_VERSION = re.compile(NPM_FULL)
NPM_RANGE_TOKEN = re.compile(rf'(?:<=|>=|[=<>~^])?(?:{NPM_FULL}|{NPM_NUM}(?:\.{NPM_NUM})?)')
NPM_RANGE_OPERATORS = frozenset(('<=', '>=', '=', '<', '>', '~', '^'))
# npm-package-arg's archive-suffix dispatch precedes registry version parsing;
# the unescaped dot in tar.gz is intentional, including tarXgz-like suffixes.
NPM_ARCHIVE = re.compile(r'\.(?:tgz|tar.gz|tar)$', re.IGNORECASE | re.ASCII)
NPM_SPEC_LIMIT = 256


def valid_npm_pin(spec):
    return (isinstance(spec, str) and 0 < len(spec) <= NPM_SPEC_LIMIT and spec.isascii()
            and not NPM_ARCHIVE.search(spec) and NPM_VERSION.fullmatch(spec) is not None)


def valid_npm_edge_spec(spec):
    """Allow only bounded ASCII registry-range shapes used by this lock, not npm resolution."""
    if (not isinstance(spec, str) or not 0 < len(spec) <= NPM_SPEC_LIMIT or not spec.isascii()
            or spec.strip(' ') != spec or any(char.isspace() and char != ' ' for char in spec)
            or NPM_ARCHIVE.search(spec)):
        return False
    if spec == '*':
        return True
    for clause in spec.split('||'):
        tokens = iter(clause.split())
        first = True
        for token in tokens:
            first = False
            if token in NPM_RANGE_OPERATORS:
                token += next(tokens, '')
            if NPM_ARCHIVE.search(token) or not NPM_RANGE_TOKEN.fullmatch(token):
                return False
        if first:
            return False
    return True


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def save_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def npm_dependency_locations(location, name, *, peer=False):
    # Under the canonical npm layout, search the requiring package's own
    # node_modules before each enclosing package's node_modules and the root.
    # Peers must instead be installed alongside the requiring package or above it.
    if peer:
        location = location.rpartition('/node_modules/')[0]
    while True:
        yield f'{location}/node_modules/{name}' if location else f'node_modules/{name}'
        if not location:
            break
        location = location.rpartition('/node_modules/')[0]


def check_mandatory_npm_edges(packages):
    """Check structural completeness of mandatory dependency edges, not semver ranges."""
    for location, package in packages.items():
        dependencies = package.get('dependencies', {})
        optional = package.get('optionalDependencies', {})
        peers = package.get('peerDependencies', {})
        peer_meta = package.get('peerDependenciesMeta', {})
        # Inspect raw values even for optional, overridden and dev declarations.
        # Structural presence below still applies only to mandatory runtime/peer edges.
        for edges in (dependencies, package.get('devDependencies', {}), optional, peers):
            if not isinstance(edges, dict) or any(not re.fullmatch(NPM_NAME, name)
                                                  or not valid_npm_edge_spec(spec)
                                                  for name, spec in edges.items()):
                raise ValueError(f'Invalid npm dependency declarations at {location or "root"}')
        if not isinstance(peer_meta, dict) or any(not isinstance(meta, dict) for meta in peer_meta.values()):
            raise ValueError(f'Invalid npm peer metadata at {location or "root"}')

        # npm optionalDependencies override dependencies of the same name;
        # optional peers are allowed to be absent as well.
        for name in sorted(dependencies.keys() - optional.keys()):
            if not any(path in packages for path in npm_dependency_locations(location, name)):
                raise ValueError(f'Missing mandatory npm dependency at {location or "root"}: {name}')
        for name in sorted(peers):
            if peer_meta.get(name, {}).get('optional') is True:
                continue
            if not any(path in packages for path in npm_dependency_locations(location, name, peer=True)):
                raise ValueError(f'Missing mandatory npm peer at {location or "root"}: {name}')


def lock_inventory(project, output, *, lock_only=False):
    manifest = policy_json((project / 'package.json').read_bytes())
    lock_file = project / 'package-lock.json'
    lock_bytes = lock_file.read_bytes()
    lock = policy_json(lock_bytes)
    if not isinstance(manifest, dict) or not isinstance(lock, dict) or lock.get('lockfileVersion') != 3:
        raise ValueError('Unexpected npm lockfile version')
    packages = lock.get('packages')
    if not isinstance(packages, dict) or not isinstance(packages.get(''), dict):
        raise ValueError('Invalid npm lockfile package inventory')
    direct_kinds = ('dependencies', 'devDependencies', 'optionalDependencies', 'peerDependencies')
    for kind in direct_kinds:
        if not isinstance(manifest.get(kind, {}), dict) or manifest.get(kind, {}) != packages[''].get(kind, {}):
            raise ValueError(f'Lockfile differs from manifest {kind}')

    inventory = []
    direct = set()
    # All declared root packages must be pinned in the lock, including optional and
    # peer packages; optional installation does not relax the source evidence policy.
    for kind in direct_kinds:
        for name, version in manifest.get(kind, {}).items():
            row = packages.get(f'node_modules/{name}')
            if (not re.fullmatch(NPM_NAME, name) or not valid_npm_pin(version) or not isinstance(row, dict)
                    or row.get('version') != version):
                raise ValueError(f'Direct npm package differs from pinned manifest: {name}')
            direct.add(name)
    for location, package in sorted(packages.items()):
        if not location:
            continue
        if not NPM_LOCATION.fullmatch(location):
            raise ValueError(f'Invalid npm package location at {location}')
        name = location.rsplit('node_modules/', 1)[-1]
        version = package.get('version') if isinstance(package, dict) else None
        if (not valid_npm_pin(version)
                or package.get('name', name) != name or package.get('link', False) is not False):
            raise ValueError(f'Invalid npm package identity at {location}')
        expected = f'https://registry.npmjs.org/{name}/-/{name.rsplit("/", 1)[-1]}-{version}.tgz'
        integrity = package.get('integrity')
        try:
            valid_integrity = (isinstance(integrity, str) and integrity.startswith('sha512-')
                               and len(base64.b64decode(integrity.removeprefix('sha512-'), validate=True)) == 64)
        except (ValueError, TypeError):
            valid_integrity = False
        if package.get('resolved') != expected or not valid_integrity:
            raise ValueError(f'Untrusted npm source or integrity at {location}')
        entry = {'name': name, 'version': package['version'], 'path': location, 'integrity': integrity,
                 'direct': location == f'node_modules/{name}' and name in direct,
                 'scope': 'development' if package.get('dev') else 'runtime-or-optional'}
        license_id = package.get('license')
        installed_path = project / location / 'package.json'
        # A preinstall check must depend only on the committed manifest/lock,
        # never on stale or externally linked node_modules from an earlier run.
        if not lock_only and not license_id and installed_path.is_file():
            if not installed_path.resolve().is_relative_to(project.resolve()):
                raise ValueError(f'Installed npm package manifest escapes project at {location}')
            installed = read_json(installed_path)
            if installed.get('name') == name and installed.get('version') == package['version']:
                license_id = installed.get('license')
        entry['license'] = license_id
        entry['license_assessment'] = ('permissive-listed' if isinstance(license_id, str) and license_id in PERMISSIVE
                                       else 'review-required')
        inventory.append(entry)

    check_mandatory_npm_edges(packages)
    fixed = [entry for entry in inventory if entry['name'] == 'fflate']
    if not fixed or any(not re.fullmatch(r'\d+\.\d+\.\d+', entry['version'])
                        or tuple(map(int, entry['version'].split('.'))) < (0, 8, 4) for entry in fixed):
        raise ValueError('fflate must retain the 0.8.4 security floor')
    critical = []
    for package in CRITICAL_TRANSITIVES:
        for entry in inventory:
            if entry['name'] != package:
                continue
            parents = [location or 'root' for location, row in sorted(packages.items())
                       if any(package in row.get(kind, {}) for kind in ('dependencies', 'optionalDependencies'))]
            critical.append({**entry, 'declared_by': parents})

    save_json(output, {'lock_sha256': hashlib.sha256(lock_bytes).hexdigest(),
                       'package_count': len(inventory), 'packages': inventory,
                       'licenses_to_review': sum(entry['license_assessment'] == 'review-required'
                                                 for entry in inventory),
                       'critical_transitives': critical})


def is_manifest_digest(root, path, line, rule):
    if rule != 'generic-api-key' or not MANIFEST.fullmatch(path):
        return False
    manifest = root / path
    rows = manifest.read_text(encoding='utf-8').splitlines()
    if not 1 <= line <= len(rows) or not (match := HASH_LINE.fullmatch(rows[line - 1])):
        return False
    key, sha = match.groups()
    sidecar = manifest.with_name(manifest.name + '.sha256')
    expected = f'{hashlib.sha256(manifest.read_bytes()).hexdigest()}  {manifest.name}'
    return (sidecar.is_file() and sidecar.read_text(encoding='utf-8').strip() == expected
            and read_json(manifest).get('candidate_verification_files', {}).get(key) == sha)


def secret_evidence(root, report, output):
    findings = []
    known_hashes = 0
    for finding in read_json(report):
        relative = Path(finding['File']).relative_to('/source').as_posix()
        # Do not forward source lines, match values, fingerprints or excerpts.
        rule, line = finding['RuleID'], finding['StartLine']
        if is_manifest_digest(root, relative, line, rule):
            known_hashes += 1
        else:
            findings.append({'file': relative, 'line': line, 'rule': rule})
    save_json(output, {'scope': 'tracked current tree', 'matched_manifest_digests': known_hashes, 'findings': findings})
    return bool(findings)


IMAGE_ANALYSES = {
    'staged-api': {'os-pkgs', 'node-pkg'},
    'staged-postgres': {'os-pkgs', 'gobinary'},
    'staged-nginx': {'os-pkgs'},
}
SEVERITIES = ('UNKNOWN', 'LOW', 'MEDIUM', 'HIGH', 'CRITICAL')
IMAGE_DIGEST = re.compile(r'sha256:[a-f0-9]{64}')
SHA256 = re.compile(r'[a-f0-9]{64}')
VULNERABILITY_ID = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9._-]{2,119}')
BASELINE_ARCHIVE = 'docs/current-qualification/archives/9c9ba37/16665127947.zip'
BASELINE_ARCHIVE_SHA256 = '6a5697e940b760385244b32029e94a8095da1f34c3095293eb876eaaa17245db'
BASELINE_COMMIT = '9c9ba370da92c3522df456e056aa4d6f156e0ffc'
BASELINE_RUN = 49087408799
EXCEPTION_FIELDS = {
    'vulnerability_id', 'image', 'image_digest', 'package', 'installed_version',
    'basis', 'rationale', 'evidence', 'reviewer', 'created_at', 'review_by',
}


def text_value(value):
    return isinstance(value, str) and bool(value.strip())


def candidate_match(entry):
    return (entry['image'], entry['vulnerability_id'], entry['package'], entry['installed_version'])


def exact_match(entry):
    return (*candidate_match(entry), entry['image_digest'])


def file_digest(path):
    with path.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def policy_json(payload):
    """Reject ambiguous JSON at the vulnerability-policy evidence boundary."""
    def unique_object(pairs):
        parsed = {}
        for key, value in pairs:
            if key in parsed:
                raise ValueError('DUPLICATE_POLICY_JSON_MEMBER')
            parsed[key] = value
        return parsed

    def reject_constant(_):
        raise ValueError('INVALID_POLICY_JSON_VALUE')

    return json.loads(payload.decode('utf-8'), object_pairs_hook=unique_object, parse_constant=reject_constant)


def package_index(packages):
    """Bind Trivy findings to exact package identities, including Debian epoch and release."""
    indexed = {}
    if not isinstance(packages, list) or not packages:
        raise ValueError('INCOMPLETE_PACKAGE_INVENTORY')
    for package in packages:
        if not isinstance(package, dict) or not all(
            text_value(package.get(key)) for key in ('ID', 'Name', 'Version')
        ):
            raise ValueError('INCOMPLETE_PACKAGE_INVENTORY')
        epoch, release = package.get('Epoch', 0), package.get('Release', '')
        source = package.get('SrcName') or package['Name']
        if type(epoch) is not int or epoch < 0 or not isinstance(release, str) or not text_value(source):
            raise ValueError('INVALID_PACKAGE_IDENTITY')
        version = (f'{epoch}:' if epoch else '') + package['Version'] + (f'-{release}' if release else '')
        indexed[package['ID'], package['Name'], version] = source
    return indexed


def parse_container_report(report, label, expected_digest=None):
    """Ensure the report describes a fully analyzed image before scoring its CVEs."""
    if not isinstance(report, dict) or report.get('SchemaVersion') != 2 or report.get('ArtifactType') != 'container_image':
        raise ValueError('UNSUPPORTED_REPORT_SCHEMA')
    if report.get('Error') or report.get('Errors'):
        raise ValueError('REPORT_SCANNER_ERROR')
    metadata = report.get('Metadata')
    image_digest = metadata.get('ImageID') if isinstance(metadata, dict) else None
    if not isinstance(image_digest, str) or not IMAGE_DIGEST.fullmatch(image_digest):
        raise ValueError('MISSING_IMAGE_IDENTITY')
    operating_system = metadata.get('OS')
    family = operating_system.get('Family') if isinstance(operating_system, dict) else None
    if not text_value(family):
        raise ValueError('INCOMPLETE_OS_ANALYSIS')
    if expected_digest is not None and image_digest != expected_digest:
        raise ValueError('IMAGE_DIGEST_MISMATCH')
    results = report.get('Results')
    if not isinstance(results, list) or not results:
        raise ValueError('INCOMPLETE_PACKAGE_ANALYSIS')
    analyses = set()
    totals = dict.fromkeys(SEVERITIES, 0)
    findings = []
    for result in results:
        if (not isinstance(result, dict) or not text_value(result.get('Class'))
                or not text_value(result.get('Type')) or not text_value(result.get('Target'))):
            raise ValueError('INCOMPLETE_PACKAGE_ANALYSIS')
        packages = package_index(result.get('Packages'))
        vulnerabilities = result.get('Vulnerabilities', [])
        if not isinstance(vulnerabilities, list):
            raise ValueError('INVALID_VULNERABILITY_INVENTORY')
        analyses.add((result['Class'], result['Type']))
        for vulnerability in vulnerabilities:
            if not isinstance(vulnerability, dict):
                raise ValueError('INVALID_VULNERABILITY_INVENTORY')
            severity, ident = vulnerability.get('Severity'), vulnerability.get('VulnerabilityID')
            name, version = vulnerability.get('PkgName'), vulnerability.get('InstalledVersion')
            fixed_version = vulnerability.get('FixedVersion', '')
            if (severity not in SEVERITIES or not isinstance(ident, str) or not VULNERABILITY_ID.fullmatch(ident)
                    or not text_value(name) or not text_value(version) or not isinstance(fixed_version, str)):
                raise ValueError('INVALID_VULNERABILITY_INVENTORY')
            package_id = vulnerability.get('PkgID')
            if not isinstance(package_id, str) or (package_id, name, version) not in packages:
                raise ValueError('VULNERABILITY_PACKAGE_MISMATCH')
            totals[severity] += 1
            if severity in {'HIGH', 'CRITICAL'}:
                findings.append({
                    'image': label, 'image_digest': image_digest, 'vulnerability_id': ident,
                    'package': name, 'installed_version': version, 'fixed_version': fixed_version,
                    'severity': severity, 'target': result['Target'], 'package_type': result['Type'],
                    'source_package': packages[package_id, name, version],
                    'scanner_status': vulnerability.get('Status'),
                    'scanner_advisory_url': vulnerability.get('PrimaryURL'),
                })
    expected = {('os-pkgs', family)}
    expected.update(('lang-pkgs', kind) for kind in IMAGE_ANALYSES[label] - {'os-pkgs'})
    if not expected <= analyses:
        raise ValueError('REQUIRED_IMAGE_ANALYSIS_MISSING')
    return {'name': label, 'image_digest': image_digest, 'severity_counts': totals, 'findings': findings}


def historic_critical(root):
    payload = (root / BASELINE_ARCHIVE).read_bytes()
    if hashlib.sha256(payload).hexdigest() != BASELINE_ARCHIVE_SHA256:
        raise ValueError('BASELINE_ARCHIVE_MISMATCH')
    with zipfile.ZipFile(BytesIO(payload)) as archive:
        baseline = set()
        for label in IMAGE_ANALYSES:
            member = f'supply-chain/{label}.json'
            if archive.namelist().count(member) != 1:
                raise ValueError('BASELINE_IMAGE_REPORT_MISSING')
            image = parse_container_report(policy_json(archive.read(member)), label)
            baseline.update(candidate_match(entry) for entry in image['findings'] if entry['severity'] == 'CRITICAL')
    return baseline


def exception_status(registry, images, today, trusted_review_hashes):
    """The checked-in registry only proposes exceptions. Trust is external to it."""
    if (not isinstance(registry, dict) or set(registry) != {'schema_version', 'exceptions'}
            or registry['schema_version'] != 1 or not isinstance(registry['exceptions'], list)):
        raise ValueError('INVALID_EXCEPTION_REGISTRY')
    current = {exact_match(entry) for image in images for entry in image['findings']}
    matched = {}
    reviews = []
    errors = []
    observed_keys = set()
    for index, entry in enumerate(registry['exceptions']):
        try:
            if not isinstance(entry, dict) or set(entry) != EXCEPTION_FIELDS:
                raise ValueError('INCOMPLETE_EXCEPTION')
            if (not all(text_value(entry[key]) for key in EXCEPTION_FIELDS - {'evidence'})
                    or entry['image'] not in IMAGE_ANALYSES or not IMAGE_DIGEST.fullmatch(entry['image_digest'])
                    or not re.fullmatch(r'CVE-\d{4}-\d{4,}', entry['vulnerability_id'])
                    or entry['basis'] not in {'not_applicable', 'temporary_risk'}):
                raise ValueError('INVALID_EXCEPTION_FIELDS')
            evidence = entry['evidence']
            if not isinstance(evidence, list) or not evidence or any(
                not isinstance(item, dict) or set(item) != {'ref', 'sha256'} or not text_value(item['ref'])
                or not isinstance(item['sha256'], str) or not SHA256.fullmatch(item['sha256'])
                for item in evidence
            ):
                raise ValueError('MISSING_EXCEPTION_EVIDENCE')
            if any(not re.fullmatch(r'\d{4}-\d{2}-\d{2}', entry[field]) for field in ('created_at', 'review_by')):
                raise ValueError('INVALID_EXCEPTION_DATES')
            try:
                created, deadline = (date.fromisoformat(entry[field]) for field in ('created_at', 'review_by'))
            except ValueError:
                raise ValueError('INVALID_EXCEPTION_DATES') from None
            if created > today or deadline <= created:
                raise ValueError('INVALID_EXCEPTION_DATES')
            if deadline <= today:
                raise ValueError('EXPIRED_EXCEPTION')
            key = exact_match(entry)
            if key not in current:
                raise ValueError('EXCEPTION_IMAGE_OR_PACKAGE_MISMATCH')
            if key in observed_keys:
                raise ValueError('DUPLICATE_EXCEPTION')
            observed_keys.add(key)
            digest = hashlib.sha256(json.dumps(entry, sort_keys=True, separators=(',', ':'),
                                               ensure_ascii=False).encode('utf-8')).hexdigest()
            trusted = digest in trusted_review_hashes
            reviews.append({'index': index, 'sha256': digest, 'status': 'TRUSTED' if trusted else 'UNVERIFIED'})
            if trusted:
                matched[key] = entry['basis']
        except ValueError as error:
            errors.append({'exception_index': index, 'problem': str(error)})
    return matched, reviews, errors


def container_summary(root, scan_state, registry, report_dir, output, *, today=None, trusted_review_hashes=frozenset()):
    report = {'scan_execution': 'FAILED', 'report_integrity': 'INVALID',
              'vulnerability_assessment': 'NOT_ASSESSED',
              'technical_qualification': 'BLOCKED', 'production_security_readiness': 'BLOCKED',
              'production_release_authorized': False, 'images': [], 'errors': []}
    analyses = report['images']
    errors = report['errors']
    try:
        state = policy_json(scan_state.read_bytes())
        if not isinstance(state, dict) or set(state) != set(IMAGE_ANALYSES):
            raise ValueError('SCAN_STATE_INCOMPLETE')
    except (OSError, ValueError):
        state = {}
        errors.append({'problem': 'SCAN_STATE_INCOMPLETE'})
    if all(isinstance(state.get(label), dict) and state[label].get('status') == 'completed'
           for label in IMAGE_ANALYSES):
        report['scan_execution'] = 'COMPLETED'
    for label in IMAGE_ANALYSES:
        try:
            execution = state.get(label)
            if not isinstance(execution, dict) or execution.get('status') != 'completed':
                raise ValueError('SCANNER_EXECUTION_FAILED_OR_MISSING')
            digest = execution.get('image_digest')
            if not isinstance(digest, str) or not IMAGE_DIGEST.fullmatch(digest):
                raise ValueError('MISSING_IMAGE_IDENTITY')
            payload = (report_dir / f'{label}.json').read_bytes()
            report_sha256 = hashlib.sha256(payload).hexdigest()
            if report_sha256 != execution.get('report_sha256'):
                raise ValueError('SCAN_REPORT_HASH_MISMATCH')
            analysis = parse_container_report(policy_json(payload), label, digest)
            analyses.append({**analysis, 'report_sha256': report_sha256})
        except OSError:
            errors.append({'image': label, 'problem': 'SCAN_REPORT_MISSING'})
        except (TypeError, ValueError) as error:
            errors.append({'image': label, 'problem': str(error) if not isinstance(error, json.JSONDecodeError)
                           else 'INVALID_REPORT_JSON'})
    if errors:
        save_json(output, report)
        return False

    report['report_integrity'] = 'VERIFIED'
    try:
        historic = historic_critical(root)
        reviewed, reviews, exception_errors = exception_status(
            policy_json(registry.read_bytes()), analyses, today or datetime.now(timezone.utc).date(), trusted_review_hashes,
        )
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        errors.append({'problem': 'VULNERABILITY_POLICY_INPUT_UNAVAILABLE', 'kind': type(error).__name__})
        save_json(output, report)
        return False

    report['baseline'] = {'source_commit': BASELINE_COMMIT, 'ci_run_id': BASELINE_RUN,
                          'artifact_sha256': BASELINE_ARCHIVE_SHA256, 'critical_keys': len(historic)}
    report['exception_reviews'] = reviews
    errors.extend(exception_errors)
    open_high = 0
    open_critical = 0
    new_critical = 0
    for image in analyses:
        for entry in image['findings']:
            approved = reviewed.get(exact_match(entry))
            entry['applicability'] = 'NOT_APPLICABLE_REVIEWED' if approved == 'not_applicable' else 'PENDING_REVIEW'
            entry['exception'] = approved
            is_critical = entry['severity'] == 'CRITICAL'
            entry['new_critical'] = is_critical and candidate_match(entry) not in historic
            if approved == 'not_applicable':
                continue
            if is_critical:
                open_critical += 1
                new_critical += bool(entry['new_critical'] and approved != 'temporary_risk')
            else:
                open_high += 1
    report['summary'] = {'open_critical': open_critical, 'open_high': open_high,
                         'new_critical_without_reviewed_exception': new_critical}
    report['vulnerability_assessment'] = ('INVALID_EXCEPTIONS' if errors else
                                          'REVIEW_REQUIRED' if open_critical or open_high else 'NO_OPEN_HIGH_CRITICAL')
    if not errors and not new_critical:
        report['technical_qualification'] = 'ELIGIBLE_FOR_OTHER_CHECKS'
    if not errors and not (open_critical or open_high):
        report['production_security_readiness'] = 'NO_OPEN_HIGH_CRITICAL'
    save_json(output, report)
    return report['technical_qualification'] == 'ELIGIBLE_FOR_OTHER_CHECKS'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='operation', required=True)
    lock = commands.add_parser('lock')
    lock.add_argument('project', type=Path)
    lock.add_argument('output', type=Path)
    lock.add_argument('--lock-only', action='store_true', help='Do not inspect installed package manifests')
    scan = commands.add_parser('secrets')
    scan.add_argument('root', type=Path)
    scan.add_argument('report', type=Path)
    scan.add_argument('output', type=Path)
    images = commands.add_parser('images')
    images.add_argument('output', type=Path)
    images.add_argument('--root', required=True, type=Path)
    images.add_argument('--scan-state', required=True, type=Path)
    images.add_argument('--exceptions', required=True, type=Path)
    images.add_argument('--report-dir', required=True, type=Path)
    args = parser.parse_args()
    if args.operation == 'lock':
        lock_inventory(args.project, args.output, lock_only=args.lock_only)
    elif args.operation == 'secrets':
        if secret_evidence(args.root, args.report, args.output):
            raise SystemExit('Secret scan matched findings; use the redacted file/line/rule report')
    else:
        if not container_summary(args.root, args.scan_state, args.exceptions, args.report_dir, args.output):
            raise SystemExit('Container vulnerability qualification blocked. See redacted assessment.')


if __name__ == '__main__':
    main()
