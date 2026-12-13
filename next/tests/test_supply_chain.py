"""Control tests that never need downloads, package installs or Docker."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'next/tools'))
from supply_chain import is_manifest_digest, lock_inventory, secret_evidence


class SupplyChainTests(unittest.TestCase):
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


if __name__ == '__main__':
    unittest.main()
