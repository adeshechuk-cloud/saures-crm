"""Prepare the archived W1.1 source and evidence for disconnected read-only review."""

import argparse
import hashlib
import json
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SOURCE = '085912b028d2af9d3db1f2179c8970b00b618bf7'
EVIDENCE = '512997127aa5870931b521cbfcfdd133156ccfc4'
RANGE_START = 'c089ed302f86c20b43cdb6462fb00eeb5f85da2b'
EVIDENCE_DIR = 'docs/current-qualification'
MANIFESTS = ('evidence-085912b.json', 'evidence-085912b-e0.json')
REPORTS = ('review-c089ed3.md', 'review-085912b.md')


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT, timeout=30)


def sha256(content):
    return hashlib.sha256(content).hexdigest()


def prepare(directory):
    git('merge-base', '--is-ancestor', SOURCE, EVIDENCE)
    tree = git('rev-parse', f'{SOURCE}^{{tree}}').decode().strip()
    source = git('archive', '--format=tar', SOURCE)
    review = {name: git('show', f'{EVIDENCE}:{EVIDENCE_DIR}/{name}') for name in REPORTS}
    for name in MANIFESTS:
        manifest = git('show', f'{EVIDENCE}:{EVIDENCE_DIR}/{name}')
        checksum_name = f'{name}.sha256'
        checksum = git('show', f'{EVIDENCE}:{EVIDENCE_DIR}/{checksum_name}')
        if checksum != f'{sha256(manifest)}  {name}\n'.encode():
            raise ValueError(f'Stored checksum mismatch: {name}')
        identity = json.loads(manifest)
        if (identity['commit'], identity['tree'], identity['ci_head_sha']) != (SOURCE, tree, SOURCE):
            raise ValueError(f'Stored source identity mismatch: {name}')
        review.update({name: manifest, checksum_name: checksum})
    review.update({
        'source.tar': source,
        'source.patch': git('diff', '--no-ext-diff', '--no-textconv', RANGE_START, SOURCE),
        'identity.json': (json.dumps({
            'source_commit': SOURCE,
            'source_tree': tree,
            'review_range_start': RANGE_START,
            'evidence_commit': EVIDENCE,
            'review_status': 'REVIEW_PENDING',
        }, indent=2) + '\n').encode(),
    })
    directory.mkdir(mode=0o755, parents=False)
    directory.chmod(0o755)
    for name, content in sorted(review.items()):
        path = directory / name
        path.write_bytes(content)
        path.chmod(0o444)
    checksums = ''.join(f'{sha256(content)}  {name}\n' for name, content in sorted(review.items()))
    checksum_path = directory / 'SHA256SUMS'
    checksum_path.write_text(checksums, encoding='ascii')
    checksum_path.chmod(0o444)
    directory.chmod(0o555)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='new package directory')
    prepare(parser.parse_args().output)
