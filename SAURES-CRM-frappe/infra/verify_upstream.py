"""Verify official tagged upstream runtime content (tag alone is not sufficient)."""
import hashlib
import json
from pathlib import Path
import re
import sys

import crm
import frappe

root = Path('/home/frappe/frappe-bench/apps/crm')
manifest = json.loads(Path('/opt/saures/crm-release-tree.json').read_text(encoding='utf-8'))
assert manifest['tag'] == 'v16.10.0'
assert manifest['commit'] == '3f710ff8f656032a52e9ba7a582d760d78df0d2a'
assert len(manifest['files']) == 1264
assert crm.__version__ == '16.10.0'
assert re.fullmatch(r'16\.\d+\.\d+(?:[.-].+)?', frappe.__version__)
assert sys.version_info[:2] == (3, 14), 'Frappe v16 requires Python 3.14'
for path, expected in manifest['files'].items():
    file = root / path
    if not file.is_file() or file.is_symlink() or not file.resolve().is_relative_to(root.resolve()):
        raise RuntimeError('Missing or redirected exact upstream file: ' + path)
    data = file.read_bytes()
    actual = hashlib.sha1(f'blob {len(data)}\0'.encode('ascii') + data).hexdigest()
    if actual != expected:
        raise RuntimeError('Upstream release source differs: ' + path)
print(json.dumps({'crm': crm.__version__, 'frappe': frappe.__version__, 'python': sys.version.split()[0], 'crm_commit': manifest['commit'], 'verified_files': len(manifest['files'])}))
