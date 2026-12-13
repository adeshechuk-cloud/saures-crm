"""Collect reproducible candidate supply-chain evidence without uploading secrets."""
import argparse
import base64
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urlsplit


CRITICAL_TRANSITIVES = ('fflate', 'multer', 'busboy', 'streamsearch', 'express', 'path-to-regexp')
PERMISSIVE = {'MIT', 'Apache-2.0', 'ISC', 'BSD-2-Clause', 'BSD-3-Clause', '0BSD'}
MANIFEST = re.compile(r'docs/current-qualification/evidence-[0-9a-f]{7}(?:-e0)?\.json')
HASH_LINE = re.compile(r'\s*"([^"\n]+)": "([a-f0-9]{64})",?')


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def save_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def lock_inventory(project, output):
    manifest = read_json(project / 'package.json')
    lock_file = project / 'package-lock.json'
    lock = read_json(lock_file)
    if lock['lockfileVersion'] != 3:
        raise ValueError('Unexpected npm lockfile version')
    packages = lock['packages']
    for kind in ('dependencies', 'devDependencies', 'optionalDependencies', 'peerDependencies'):
        if manifest.get(kind, {}) != packages[''].get(kind, {}):
            raise ValueError(f'Lockfile differs from manifest {kind}')

    inventory = []
    direct = set(manifest.get('dependencies', {})) | set(manifest.get('devDependencies', {}))
    for location, package in sorted(packages.items()):
        if not location:
            continue
        source = urlsplit(package['resolved'])
        name = location.rsplit('node_modules/', 1)[-1]
        integrity = package['integrity']
        if (source.scheme != 'https' or source.netloc != 'registry.npmjs.org'
                or not source.path.endswith('.tgz') or source.query or source.fragment
                or not integrity.startswith('sha512-')
                or len(base64.b64decode(integrity.removeprefix('sha512-'), validate=True)) != 64):
            raise ValueError(f'Untrusted npm source or integrity at {location}')
        entry = {'name': name, 'version': package['version'], 'path': location, 'integrity': integrity,
                 'direct': location == f'node_modules/{name}' and name in direct,
                 'scope': 'development' if package.get('dev') else 'runtime-or-optional'}
        license_id = package.get('license')
        installed_path = project / location / 'package.json'
        if not license_id and installed_path.is_file():
            installed = read_json(installed_path)
            if installed.get('name') == name and installed.get('version') == package['version']:
                license_id = installed.get('license')
        entry['license'] = license_id
        entry['license_assessment'] = ('permissive-listed' if isinstance(license_id, str) and license_id in PERMISSIVE
                                       else 'review-required')
        inventory.append(entry)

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

    save_json(output, {'lock_sha256': hashlib.sha256(lock_file.read_bytes()).hexdigest(),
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


def container_summary(paths, output):
    images = []
    for path in paths:
        report = read_json(path)
        totals = {severity: 0 for severity in ('UNKNOWN', 'LOW', 'MEDIUM', 'HIGH', 'CRITICAL')}
        unresolved = []
        for result in report.get('Results', []):
            for vulnerability in result.get('Vulnerabilities', []):
                severity = vulnerability['Severity']
                totals[severity] += 1
                if severity in {'HIGH', 'CRITICAL'}:
                    unresolved.append({key: vulnerability.get(key) for key in
                                       ('VulnerabilityID', 'PkgName', 'InstalledVersion', 'FixedVersion', 'Severity')})
        image_id = report['Metadata']['ImageID']
        if not image_id.startswith('sha256:') or not report.get('Results'):
            raise ValueError('Container report lacks image identity or package analysis')
        images.append({'name': path.stem, 'image_id': image_id,
                       'severity_counts': totals, 'high_or_critical_for_review': unresolved})
    save_json(output, {'assessment': 'REVIEW_REQUIRED', 'images': images})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='operation', required=True)
    lock = commands.add_parser('lock')
    lock.add_argument('project', type=Path)
    lock.add_argument('output', type=Path)
    scan = commands.add_parser('secrets')
    scan.add_argument('root', type=Path)
    scan.add_argument('report', type=Path)
    scan.add_argument('output', type=Path)
    images = commands.add_parser('images')
    images.add_argument('output', type=Path)
    images.add_argument('reports', nargs='+', type=Path)
    args = parser.parse_args()
    if args.operation == 'lock':
        lock_inventory(args.project, args.output)
    elif args.operation == 'secrets':
        if secret_evidence(args.root, args.report, args.output):
            raise SystemExit('Secret scan matched findings; use the redacted file/line/rule report')
    else:
        container_summary(args.reports, args.output)


if __name__ == '__main__':
    main()
