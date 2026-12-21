"""Control tests that never need downloads, package installs or Docker."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from datetime import date
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'next/tools'))
from supply_chain import (
    IMAGE_ANALYSES, container_summary, file_digest, historic_critical,
    is_manifest_digest, lock_inventory, secret_evidence,
)


class SupplyChainTests(unittest.TestCase):
    def test_preinstall_inventory_ignores_stale_installed_manifests(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / 'package.json').write_bytes((ROOT / 'next/package.json').read_bytes())
            lock = json.loads((ROOT / 'next/package-lock.json').read_bytes())
            # The postinstall evidence can obtain license metadata from an
            # installed manifest; lock-only validation must not even read it.
            lock['packages']['node_modules/fflate'].pop('license', None)
            (path / 'package-lock.json').write_text(json.dumps(lock), encoding='utf-8')
            stale = path / 'node_modules/fflate/package.json'
            stale.parent.mkdir(parents=True)
            stale.write_text('{not json', encoding='utf-8')
            report = path / 'preinstall.json'
            lock_inventory(path, report, lock_only=True)
            entry = next(row for row in json.loads(report.read_bytes())['packages']
                         if row['path'] == 'node_modules/fflate')
            self.assertIsNone(entry['license'])
            self.assertEqual(entry['license_assessment'], 'review-required')
            with self.assertRaises(json.JSONDecodeError):
                lock_inventory(path, path / 'postinstall.json')

    def test_lock_rejects_registry_tarball_identity_mismatch(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            for filename in ('package.json', 'package-lock.json'):
                (path / filename).write_bytes((ROOT / 'next' / filename).read_bytes())
            lock = path / 'package-lock.json'
            original = json.loads(lock.read_text(encoding='utf-8'))
            for resolved in ('https://registry.npmjs.org/fflate/-/fflate-0.8.3.tgz',
                             'https://registry.npmjs.org/other/-/other-0.8.4.tgz'):
                with self.subTest(resolved=resolved):
                    original['packages']['node_modules/fflate']['resolved'] = resolved
                    lock.write_text(json.dumps(original), encoding='utf-8')
                    with self.assertRaisesRegex(ValueError, 'Untrusted npm source'):
                        lock_inventory(path, path / 'report.json')

    def test_lock_rejects_package_paths_outside_node_modules_and_aliases(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            for filename in ('package.json', 'package-lock.json'):
                (path / filename).write_bytes((ROOT / 'next' / filename).read_bytes())
            lock = path / 'package-lock.json'
            original = json.loads(lock.read_text(encoding='utf-8'))
            for location in ('../outside', 'node_modules/../outside', 'node_modules/other/extra'):
                with self.subTest(location=location):
                    original['packages'][location] = dict(original['packages']['node_modules/fflate'])
                    lock.write_text(json.dumps(original), encoding='utf-8')
                    with self.assertRaisesRegex(ValueError, 'Invalid npm package location'):
                        lock_inventory(path, path / 'report.json')
                    del original['packages'][location]
            original['packages']['node_modules/fflate']['name'] = 'other'
            lock.write_text(json.dumps(original), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'Invalid npm package identity'):
                lock_inventory(path, path / 'report.json')

    def test_lock_rejects_duplicate_json_members(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            for filename in ('package.json', 'package-lock.json'):
                (path / filename).write_bytes((ROOT / 'next' / filename).read_bytes())
            lock = path / 'package-lock.json'
            raw = lock.read_text(encoding='utf-8')
            lock.write_text('{"lockfileVersion":3,' + raw.lstrip()[1:], encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'DUPLICATE_POLICY_JSON_MEMBER'):
                lock_inventory(path, path / 'report.json')

    def test_lock_requires_direct_package_and_manifest_exact_version(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            for filename in ('package.json', 'package-lock.json'):
                (path / filename).write_bytes((ROOT / 'next' / filename).read_bytes())
            lock = path / 'package-lock.json'
            original = json.loads(lock.read_text(encoding='utf-8'))
            target = 'node_modules/react'
            entry = original['packages'].pop(target)
            lock.write_text(json.dumps(original), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'Direct npm package differs'):
                lock_inventory(path, path / 'report.json')
            original['packages'][target] = {**entry, 'version': '18.3.2',
                                            'resolved': 'https://registry.npmjs.org/react/-/react-18.3.2.tgz'}
            lock.write_text(json.dumps(original), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'Direct npm package differs'):
                lock_inventory(path, path / 'report.json')

    def test_lock_requires_pinned_root_optional_and_peer_packages(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            manifest = path / 'package.json'
            lock = path / 'package-lock.json'
            report = path / 'report.json'
            original_manifest = (ROOT / 'next' / 'package.json').read_text(encoding='utf-8')
            original_lock = (ROOT / 'next' / 'package-lock.json').read_text(encoding='utf-8')
            for kind, name, spec in (
                    ('optionalDependencies', 'optional-probe', 'file:../outside'),
                    ('optionalDependencies', 'optional-probe', '1.0.0'),
                    ('optionalDependencies', 'body-parser', 'npm:other@2.4.0'),
                    ('optionalDependencies', 'body-parser', '2.4.1'),
                    ('peerDependencies', 'busboy', '^1.6.0'),
                    ('peerDependencies', 'busboy', 'file:../outside')):
                with self.subTest(kind=kind, name=name, spec=spec):
                    candidate_manifest = json.loads(original_manifest)
                    candidate_lock = json.loads(original_lock)
                    candidate_manifest[kind] = candidate_lock['packages'][''][kind] = {name: spec}
                    manifest.write_text(json.dumps(candidate_manifest), encoding='utf-8')
                    lock.write_text(json.dumps(candidate_lock), encoding='utf-8')
                    with self.assertRaisesRegex(ValueError, 'Direct npm package differs'):
                        lock_inventory(path, report)
                    self.assertFalse(report.exists())

    def test_lock_accepts_pinned_root_optional_and_peer_packages_as_direct(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            manifest = json.loads((ROOT / 'next' / 'package.json').read_text(encoding='utf-8'))
            lock = json.loads((ROOT / 'next' / 'package-lock.json').read_text(encoding='utf-8'))
            for kind, name in (('optionalDependencies', 'body-parser'), ('peerDependencies', 'busboy')):
                version = lock['packages'][f'node_modules/{name}']['version']
                manifest[kind] = lock['packages'][''][kind] = {name: version}
            (path / 'package.json').write_text(json.dumps(manifest), encoding='utf-8')
            (path / 'package-lock.json').write_text(json.dumps(lock), encoding='utf-8')
            report = path / 'report.json'
            lock_inventory(path, report)
            observed = json.loads(report.read_text(encoding='utf-8'))
            self.assertEqual(observed['package_count'], len(lock['packages']) - 1)
            by_path = {entry['path']: entry for entry in observed['packages']}
            self.assertIs(by_path['node_modules/body-parser']['direct'], True)
            self.assertIs(by_path['node_modules/busboy']['direct'], True)

    def test_lock_requires_transitive_dependency_at_resolvable_location(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            for filename in ('package.json', 'package-lock.json'):
                (path / filename).write_bytes((ROOT / 'next' / filename).read_bytes())
            lock = path / 'package-lock.json'
            report = path / 'report.json'
            original = json.loads(lock.read_text(encoding='utf-8'))
            packages = original['packages']
            parent = 'node_modules/express'
            target = 'node_modules/body-parser'
            self.assertIn('body-parser', packages[parent]['dependencies'])
            subtree = {key: packages.pop(key) for key in list(packages)
                       if key == target or key.startswith(target + '/node_modules/')}
            for misplaced in (False, True):
                # A package of the same name elsewhere in the tree cannot satisfy this edge.
                if misplaced:
                    for key, row in subtree.items():
                        packages['node_modules/multer/' + key] = row
                lock.write_text(json.dumps(original), encoding='utf-8')
                with self.subTest(misplaced=misplaced), self.assertRaisesRegex(
                        ValueError, r'Missing mandatory npm dependency.*express.*body-parser'):
                    lock_inventory(path, report)

    def test_lock_accepts_nested_dependency_and_hoisted_ancestors(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            for filename in ('package.json', 'package-lock.json'):
                (path / filename).write_bytes((ROOT / 'next' / filename).read_bytes())
            lock = path / 'package-lock.json'
            report = path / 'report.json'
            original = json.loads(lock.read_text(encoding='utf-8'))
            packages = original['packages']
            target = 'node_modules/body-parser'
            # Move the existing dependency and its nested content-type entry under express;
            # its other dependencies remain hoisted on the project root.
            for key in list(packages):
                if key == target or key.startswith(target + '/node_modules/'):
                    packages['node_modules/express/' + key] = packages.pop(key)
            lock.write_text(json.dumps(original), encoding='utf-8')
            lock_inventory(path, report)
            observed = json.loads(report.read_text(encoding='utf-8'))
            self.assertEqual(observed['package_count'], len(packages) - 1)
            self.assertIn('node_modules/express/node_modules/body-parser',
                          {row['path'] for row in observed['packages']})

    def test_lock_allows_optional_edges_but_requires_required_peers(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            for filename in ('package.json', 'package-lock.json'):
                (path / filename).write_bytes((ROOT / 'next' / filename).read_bytes())
            lock = path / 'package-lock.json'
            report = path / 'report.json'
            original = json.loads(lock.read_text(encoding='utf-8'))
            packages = original['packages']
            express = packages['node_modules/express']
            express['dependencies']['optional-probe'] = '1.0.0'
            express['optionalDependencies'] = {'optional-probe': '1.0.0'}
            nest = packages['node_modules/@nestjs/common']
            self.assertNotIn('node_modules/class-transformer', packages)
            lock.write_text(json.dumps(original), encoding='utf-8')
            lock_inventory(path, report)
            nest['peerDependenciesMeta']['class-transformer']['optional'] = False
            lock.write_text(json.dumps(original), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, r'Missing mandatory npm peer.*@nestjs/common.*class-transformer'):
                lock_inventory(path, report)

    def test_lock_rejects_raw_nonregistry_edge_specs_even_if_optional_or_overridden(self):
        invalid = ('file:../outside', 'https://invalid.example/probe.tgz', '../outside',
                   'git+https://invalid.example/repo', 'npm:other@1.2.3', 'latest',
                   '1.2.3-rc.tgz', '1.2.3-rc.TAR', '1.2.3-rc.tarXgz',
                   '', [], {}, None, False, 2, ' 1.0.0-rc.tgz', '1.0.0\n', '١.2.3',
                   '1.0.0-' + 'a' * 257)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            manifest = ROOT / 'next/package.json'
            (path / 'package.json').write_bytes(manifest.read_bytes())
            lockfile = path / 'package-lock.json'
            original = json.loads((ROOT / 'next/package-lock.json').read_bytes())
            report = path / 'report.json'
            for kind in ('dependencies', 'devDependencies', 'optionalDependencies', 'peerDependencies'):
                for spec in invalid:
                    with self.subTest(kind=kind, spec=spec):
                        lock = copy.deepcopy(original)
                        express = lock['packages']['node_modules/express']
                        express.setdefault(kind, {})['accepts'] = spec
                        if kind == 'dependencies':
                            express.setdefault('optionalDependencies', {})['accepts'] = '2.0.0'
                        lockfile.write_text(json.dumps(lock), encoding='utf-8')
                        with self.assertRaisesRegex(ValueError, 'Invalid npm dependency declarations'):
                            lock_inventory(path, report)
                        self.assertFalse(report.exists())

    def test_lock_rejects_archive_looking_root_pins_with_matching_registry_rows(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            original_manifest = json.loads((ROOT / 'next/package.json').read_bytes())
            original_lock = json.loads((ROOT / 'next/package-lock.json').read_bytes())
            report = path / 'report.json'
            for spec in ('2.0.0-rc.tgz', '2.0.0-rc.TAR', '2.0.0-rc.tarXgz'):
                with self.subTest(spec=spec):
                    manifest, lock = copy.deepcopy(original_manifest), copy.deepcopy(original_lock)
                    manifest['dependencies']['react'] = lock['packages']['']['dependencies']['react'] = spec
                    lock['packages']['node_modules/react'].update(
                        version=spec, resolved=f'https://registry.npmjs.org/react/-/react-{spec}.tgz')
                    (path / 'package.json').write_text(json.dumps(manifest), encoding='utf-8')
                    (path / 'package-lock.json').write_text(json.dumps(lock), encoding='utf-8')
                    with self.assertRaisesRegex(ValueError, 'Direct npm package differs'):
                        lock_inventory(path, report)
                    self.assertFalse(report.exists())

    def test_lock_preserves_supported_registry_range_shapes(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / 'package.json').write_bytes((ROOT / 'next/package.json').read_bytes())
            original = json.loads((ROOT / 'next/package-lock.json').read_bytes())
            report = path / 'report.json'
            for spec in ('2.0.0', '2', '2.0', '^2.0.0', '>= 1.0.0 < 3.0.0', '*', '^1 || ^2',
                         '^1.0.0-beta.2 || ^2.0.0'):
                with self.subTest(spec=spec):
                    lock = copy.deepcopy(original)
                    lock['packages']['node_modules/express']['dependencies']['accepts'] = spec
                    (path / 'package-lock.json').write_text(json.dumps(lock), encoding='utf-8')
                    lock_inventory(path, report)
                    self.assertEqual(json.loads(report.read_bytes())['package_count'], 230)

    def test_lock_rejects_untrusted_source(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            for filename in ('package.json', 'package-lock.json'):
                (path / filename).write_bytes((ROOT / 'next' / filename).read_bytes())
            report = path / 'report.json'
            lock_inventory(path, report)
            self.assertGreater(json.loads(report.read_text())['package_count'], 1)
            lock = path / 'package-lock.json'
            contents = json.loads(lock.read_text())
            contents['packages']['node_modules/fflate']['resolved'] = 'https://example.invalid/archive.tgz'
            lock.write_text(json.dumps(contents))
            with self.assertRaisesRegex(ValueError, 'Untrusted npm source'):
                lock_inventory(path, report)

    def test_manifest_exception_requires_field_and_hash_and_never_leaks_match(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = 'docs/current-qualification/evidence-123abcd.json'
            manifest = root / path
            manifest.parent.mkdir(parents=True)
            value = 'a' * 64
            manifest.write_text(json.dumps({'candidate_verification_files': {
                'tests/test_api.py': value}, 'other-secret': value}, indent=2) + '\n')
            sidecar = manifest.with_suffix('.json.sha256')
            sidecar.write_text(f'{hashlib.sha256(manifest.read_bytes()).hexdigest()}  {manifest.name}\n')
            self.assertTrue(is_manifest_digest(root, path, 3, 'generic-api-key'))
            self.assertFalse(is_manifest_digest(root, path, 5, 'generic-api-key'))
            self.assertFalse(is_manifest_digest(root, path, 3, 'github-pat'))
            scanner = root / 'scanner.json'
            scan = [{'File': f'/source/{path}', 'RuleID': 'generic-api-key', 'StartLine': line,
                     'Secret': value, 'Match': value} for line in (3, 5)]
            scanner.write_text(json.dumps(scan))
            output = root / 'report.json'
            self.assertTrue(secret_evidence(root, scanner, output))
            self.assertNotIn(value, output.read_text())
            sidecar.write_text('Wrong manifest digest')
            self.assertFalse(is_manifest_digest(root, path, 3, 'generic-api-key'))


class VulnerabilityPolicyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.scan_state = self.folder / 'state.json'
        self.exception_file = self.folder / 'exceptions.json'
        self.output = self.folder / 'summary.json'
        self.today = date(2026, 12, 13)
        self.digest = 'sha256:' + 'a' * 64
        self.reports = {}
        self.states = {}
        self.registry = {'schema_version': 1, 'exceptions': []}
        for image, analyses in IMAGE_ANALYSES.items():
            self.reports[image] = {
                'SchemaVersion': 2, 'ArtifactType': 'container_image', 'Metadata': {'ImageID': self.digest, 'OS': {'Family': 'debian'}},
                'Results': [{'Class': 'os-pkgs' if kind == 'os-pkgs' else 'lang-pkgs',
                             'Type': 'debian' if kind == 'os-pkgs' else kind,
                             'Target': 'synthetic target',
                             'Packages': [{'ID': 'probe@42', 'Name': 'probe', 'Version': '42'}]}
                            for kind in sorted(analyses, reverse=True)],
            }
            self.write_report(image)

    def write_report(self, image):
        path = self.folder / f'{image}.json'
        path.write_text(json.dumps(self.reports[image]), encoding='utf-8')
        self.states[image] = {'status': 'completed', 'image_digest': self.digest, 'report_sha256': file_digest(path)}

    def finding(self, ident='CVE-2030-4242', version='42', package='probe', severity='CRITICAL'):
        result = self.reports['staged-api']['Results'][0]
        package_id = f'{package}@{version}'
        result['Packages'] = [{'ID': package_id, 'Name': package, 'Version': version}]
        result['Vulnerabilities'] = [{
            'Severity': severity, 'VulnerabilityID': ident, 'PkgID': package_id,
            'PkgName': package, 'InstalledVersion': version, 'Status': 'affected',
        }]
        self.write_report('staged-api')

    def exception(self, **overrides):
        record = {
            'image': 'staged-api', 'image_digest': self.digest, 'vulnerability_id': 'CVE-2030-4242',
            'package': 'probe', 'installed_version': '42', 'basis': 'temporary_risk',
            'rationale': 'Synthetic control for an exact exception', 'reviewer': 'Synthetic reviewer',
            'evidence': [{'ref': 'synthetic://report', 'sha256': 'b' * 64}],
            'created_at': '2026-12-12', 'review_by': '2026-12-31', **overrides,
        }
        self.registry['exceptions'] = [record]
        return record

    def assess(self, *, root=ROOT, trusted_reviews=frozenset()):
        self.scan_state.write_text(json.dumps(self.states), encoding='utf-8')
        self.exception_file.write_text(json.dumps(self.registry), encoding='utf-8')
        qualified = container_summary(root, self.scan_state, self.exception_file, self.folder, self.output,
                                      today=self.today, trusted_review_hashes=trusted_reviews)
        report = json.loads(self.output.read_text(encoding='utf-8'))
        self.assertIs(report['production_release_authorized'], False)
        return qualified, report

    def test_historic_archive_is_pinned_and_preserves_critical_locations(self):
        self.assertEqual(len(historic_critical(ROOT)), 9)
        self.finding('CVE-2023-45853', '1:1.2.13.dfsg-1', 'zlib1g')
        qualified, report = self.assess()
        self.assertTrue(qualified)
        self.assertEqual(report['summary']['open_critical'], 1)
        self.assertEqual(report['production_security_readiness'], 'BLOCKED')
        broken = self.folder / 'historical'
        archive = broken / 'docs/current-qualification/archives/9c9ba37/16665127947.zip'
        archive.parent.mkdir(parents=True)
        archive.write_bytes(b'not the baseline')
        qualified, report = self.assess(root=broken)
        self.assertFalse(qualified)
        self.assertEqual(report['scan_execution'], 'COMPLETED')
        self.assertEqual(report['vulnerability_assessment'], 'NOT_ASSESSED')

    def test_new_critical_blocks_technical_qualification_even_with_untrusted_proposal(self):
        self.finding()
        self.exception()
        qualified, report = self.assess()
        self.assertFalse(qualified)
        self.assertEqual(report['scan_execution'], 'COMPLETED')
        self.assertEqual(report['exception_reviews'][0]['status'], 'UNVERIFIED')
        self.assertEqual(report['summary']['new_critical_without_reviewed_exception'], 1)
        self.assertEqual(report['images'][0]['findings'][0]['fixed_version'], '')  # unfixed remains visible.

    def test_high_findings_remain_open_without_disabling_technical_evidence(self):
        self.finding(severity='HIGH')
        qualified, report = self.assess()
        self.assertTrue(qualified)
        self.assertEqual(report['summary']['open_high'], 1)
        self.assertEqual(report['production_security_readiness'], 'BLOCKED')
        self.assertEqual(report['vulnerability_assessment'], 'REVIEW_REQUIRED')

    def test_expired_wrong_digest_and_version_and_incomplete_exceptions(self):
        self.finding()
        for changes, expected in [
            ({'review_by': '2026-12-13'}, 'EXPIRED_EXCEPTION'),
            ({'image_digest': 'sha256:' + 'd' * 64}, 'EXCEPTION_IMAGE_OR_PACKAGE_MISMATCH'),
            ({'installed_version': '43'}, 'EXCEPTION_IMAGE_OR_PACKAGE_MISMATCH'),
            ({'evidence': []}, 'MISSING_EXCEPTION_EVIDENCE'),
            ({'vulnerability_id': 'CRITICAL'}, 'INVALID_EXCEPTION_FIELDS'),
        ]:
            with self.subTest(changes=changes):
                self.exception(**changes)
                qualified, report = self.assess()
                self.assertFalse(qualified)
                self.assertIn(expected, [error['problem'] for error in report['errors']])
        del self.exception()['reviewer']
        self.assertIn('INCOMPLETE_EXCEPTION', [error['problem'] for error in self.assess()[1]['errors']])

    def test_only_exact_external_review_can_accept_temporary_risk(self):
        self.finding()
        record = self.exception()
        encoded = json.dumps(record, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
        trusted = frozenset({hashlib.sha256(encoded).hexdigest()})
        qualified, report = self.assess(trusted_reviews=trusted)
        self.assertTrue(qualified)
        self.assertEqual(report['summary']['open_critical'], 1)
        self.assertEqual(report['production_security_readiness'], 'BLOCKED')
        record['rationale'] += ' changed'
        self.assertFalse(self.assess(trusted_reviews=trusted)[0])

    def test_missing_report_and_scanner_failure_and_incomplete_report(self):
        self.states['staged-api']['status'] = 'failed'
        qualified, report = self.assess()
        self.assertFalse(qualified)
        self.assertEqual(report['scan_execution'], 'FAILED')
        self.assertEqual(report['errors'][0]['problem'], 'SCANNER_EXECUTION_FAILED_OR_MISSING')
        self.write_report('staged-api')
        (self.folder / 'staged-api.json').unlink()
        self.assertEqual(self.assess()[1]['errors'][0]['problem'], 'SCAN_REPORT_MISSING')
        del self.reports['staged-api']['Results'][0]['Packages']
        self.write_report('staged-api')
        qualified, report = self.assess()
        self.assertFalse(qualified)
        self.assertEqual(report['scan_execution'], 'COMPLETED')
        self.assertEqual(report['report_integrity'], 'INVALID')
        self.assertEqual(report['errors'][0]['problem'], 'INCOMPLETE_PACKAGE_INVENTORY')

    def test_finding_version_must_correspond_to_package_inventory(self):
        self.finding()
        report = self.reports['staged-api']['Results'][0]
        report['Packages'][0].update({'Epoch': 1, 'Release': '2', 'SrcName': 'synthetic-source'})
        report['Vulnerabilities'][0]['InstalledVersion'] = '1:42-2'
        self.write_report('staged-api')
        assessed = self.assess()[1]
        self.assertEqual(assessed['report_integrity'], 'VERIFIED')
        finding = assessed['images'][0]['findings'][0]
        self.assertEqual(finding['source_package'], 'synthetic-source')
        self.assertEqual(finding['scanner_status'], 'affected')

        for changes in ({'InstalledVersion': '1:42-3'}, {'PkgID': 'different-package-id'}):
            with self.subTest(changes=changes):
                original = report['Vulnerabilities'][0].copy()
                report['Vulnerabilities'][0].update(changes)
                self.write_report('staged-api')
                qualified, assessed = self.assess()
                self.assertFalse(qualified)
                self.assertEqual(assessed['errors'][0]['problem'], 'VULNERABILITY_PACKAGE_MISMATCH')
                report['Vulnerabilities'][0] = original

    def test_language_result_cannot_satisfy_missing_operating_system_analysis(self):
        image = 'staged-api'
        results = self.reports[image]['Results']
        operating_system = next(result for result in results if result['Class'] == 'os-pkgs')
        operating_system.update({'Class': 'lang-pkgs', 'Type': 'os-pkgs'})
        self.write_report(image)
        qualified, report = self.assess()
        self.assertFalse(qualified)
        self.assertEqual(report['errors'][0]['problem'], 'REQUIRED_IMAGE_ANALYSIS_MISSING')

    def test_reject_duplicate_report_members_even_with_matching_report_hash(self):
        image = 'staged-api'
        path = self.folder / f'{image}.json'
        path.write_text('{"SchemaVersion":1,' + path.read_text(encoding='utf-8')[1:], encoding='utf-8')
        self.states[image]['report_sha256'] = file_digest(path)
        qualified, report = self.assess()
        self.assertFalse(qualified)
        self.assertEqual(report['errors'][0]['problem'], 'DUPLICATE_POLICY_JSON_MEMBER')

    def test_report_image_mismatch_and_post_scan_substitution(self):
        self.reports['staged-api']['Metadata']['ImageID'] = 'sha256:' + 'c' * 64
        self.write_report('staged-api')
        self.assertEqual(self.assess()[1]['errors'][0]['problem'], 'IMAGE_DIGEST_MISMATCH')
        with (self.folder / 'staged-api.json').open('a', encoding='utf-8') as stream:
            stream.write(' ')
        self.assertEqual(self.assess()[1]['errors'][0]['problem'], 'SCAN_REPORT_HASH_MISMATCH')


if __name__ == '__main__':
    unittest.main()
