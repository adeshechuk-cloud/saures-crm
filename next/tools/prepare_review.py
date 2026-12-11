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
REPORTS = ('review-c089ed3.md', 'review-085912b.md')


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT, timeout=30)


def sha256(content):
    return hashlib.sha256(content).hexdigest()


def revision(value):
    return git('rev-parse', '--verify', '--end-of-options', f'{value}^{{commit}}').decode().strip()


def prepare(directory, *, source_revision=SOURCE, evidence_revision=EVIDENCE, range_start=RANGE_START):
    source_commit = revision(source_revision)
    evidence_commit = revision(evidence_revision)
    start = revision(range_start)
    git('merge-base', '--is-ancestor', start, source_commit)
    git('merge-base', '--is-ancestor', source_commit, evidence_commit)
    tree = git('rev-parse', f'{source_commit}^{{tree}}').decode().strip()
    source = git('archive', '--format=tar', source_commit)
    review = {name: git('show', f'{EVIDENCE}:{EVIDENCE_DIR}/{name}') for name in REPORTS}
    short = source_commit[:7]
    manifests = (f'evidence-{short}.json', f'evidence-{short}-e0.json')
    for name in manifests:
        manifest = git('show', f'{evidence_commit}:{EVIDENCE_DIR}/{name}')
        checksum_name = f'{name}.sha256'
        checksum = git('show', f'{evidence_commit}:{EVIDENCE_DIR}/{checksum_name}')
        if checksum != f'{sha256(manifest)}  {name}\n'.encode():
            raise ValueError(f'Stored checksum mismatch: {name}')
        identity = json.loads(manifest)
        if (identity['commit'], identity['tree'], identity['ci_head_sha']) != (source_commit, tree, source_commit):
            raise ValueError(f'Stored source identity mismatch: {name}')
        review.update({name: manifest, checksum_name: checksum})
    review.update({
        'source.tar': source,
        'source.patch': git('diff', '--no-ext-diff', '--no-textconv', start, source_commit),
        'identity.json': (json.dumps({
            'source_commit': source_commit,
            'source_tree': tree,
            'review_range_start': start,
            'evidence_commit': evidence_commit,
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
    parser.add_argument('--source', default=SOURCE)
    parser.add_argument('--evidence-revision', default=EVIDENCE)
    parser.add_argument('--range-start', default=RANGE_START)
    args = parser.parse_args()
    prepare(args.output, source_revision=args.source, evidence_revision=args.evidence_revision,
            range_start=args.range_start)
