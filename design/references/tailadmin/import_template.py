"""Import the official reference only; never install or run upstream code."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent
URL = 'https://github.com/TailAdmin/free-react-tailwind-admin-dashboard.git'


def validate(source):
    for name in ('LICENSE.md', 'package.json', 'README.md', 'src'):
        if not (source / name).exists():
            raise ValueError(f'Missing expected item: {name}')
    if not (source / 'src').is_dir():
        raise ValueError('Missing source directory')
    if 'MIT License' not in (source / 'LICENSE.md').read_text(encoding='utf-8'):
        raise ValueError('Unexpected license; review manually')
    package = json.loads((source / 'package.json').read_text(encoding='utf-8'))
    if package.get('name') != 'tailadmin-react':
        raise ValueError('Unexpected package name')
    for path in source.rglob('*'):
        if path.is_symlink():
            raise ValueError('Symlink not permitted')
    return package.get('version')


def extract_zip(archive, target):
    with zipfile.ZipFile(archive) as z:
        if sum(x.file_size for x in z.infolist()) > 300 * 1024**2:
            raise ValueError('Archive exceeds 300 MiB expanded size')
        for entry in z.infolist():
            p = entry.filename
            if '\\' in p or ':' in p or p.startswith('/') or '..' in p.split('/') or stat.S_ISLNK(entry.external_attr >> 16):
                raise ValueError('Unsafe archive entry')
        z.extractall(target)
    children = list(target.iterdir())
    if len(children) != 1 or not children[0].is_dir():
        raise ValueError('Expected one repository root directory')
    return children[0]


def import_template(root=ROOT, archive=None, ref=None):
    destination = root / 'upstream'
    if destination.exists():
        raise FileExistsError('upstream already exists; preserve or remove it manually')
    with tempfile.TemporaryDirectory(prefix='.tailadmin-', dir=root) as temp:
        temp = Path(temp)
        if archive:
            source = extract_zip(archive, temp)
            digest = hashlib.sha256()
            with archive.open('rb') as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(block)
            provenance = {'method': 'local ZIP (origin not independently verified)', 'archive_sha256': digest.hexdigest()}
        else:
            source = temp / 'source'
            subprocess.run(['git', 'clone', '--no-checkout', URL, str(source)], check=True)
            commit = subprocess.check_output(['git', '-C', str(source), 'rev-parse', '--verify', (ref or 'HEAD') + '^{commit}'], text=True).strip()
            subprocess.run(['git', '-C', str(source), 'checkout', '--detach', commit], check=True)
            shutil.rmtree(source / '.git')
            provenance = {'method': 'official Git clone', 'commit': commit}
        version = validate(source)
        provenance.update({'repository': URL, 'version': version})
        (source / '.saures-reference-origin.json').write_text(json.dumps(provenance, indent=2) + '\n', encoding='utf-8')
        source.rename(destination)
    return provenance


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--zip', type=Path, help='Official repository ZIP downloaded manually')
    group.add_argument('--ref', help='Optional Git commit SHA (otherwise default branch HEAD)')
    args = parser.parse_args()
    print(json.dumps(import_template(archive=args.zip, ref=args.ref), indent=2))
