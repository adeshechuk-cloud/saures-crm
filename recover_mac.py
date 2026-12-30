"""Offline verification and optional decryption of the MacBook transfer."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tarfile

sys.path.insert(0, str(Path(__file__).resolve().parent / 'SAURES-CRM-frappe' / 'infra'))
import local


def decrypt(folder, phrase):
    lock_bytes = local.unseal((folder / 'images.json.enc').read_bytes(), phrase,
                              {'app_tag': 'mac-recovery-v1'})
    payload = local.unseal((folder / 'owner-18800.sfrappe').read_bytes(), phrase,
                           json.loads(lock_bytes))
    aux = local.unseal((folder / 'aux-source.tar.gz.enc').read_bytes(), phrase,
                       {'app_tag': 'mac-aux-v1'})
    with tarfile.open(fileobj=io.BytesIO(payload)) as bag:
        names = ['database.sql.gz', 'site_config.json', 'public.tgz', 'private.tgz']
        if sorted(bag.getnames()) != sorted(names) or not all(x.isfile() for x in bag):
            raise ValueError('Unexpected archive contents')
        result = {name: bag.extractfile(name).read() for name in names}
    result['images.json'] = lock_bytes
    result['aux-source.tar.gz'] = aux
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--key-file', type=Path, required=True, help='Path to your separate key file')
    parser.add_argument('--out', type=Path, help='New private directory outside Git. Writes sensitive files.')
    args = parser.parse_args()
    if args.out:
        for directory in (args.out.resolve(), *args.out.resolve().parents):
            if (directory / '.git').exists():
                parser.error('Output must be outside Git')
    os.umask(0o077)
    key = args.key_file.read_text(encoding='ascii').strip()
    if len(key) != 64 or any(c not in '0123456789abcdef' for c in key):
        parser.error('Unexpected key format')
    files = decrypt(args.folder, key)
    print('Authenticated all three encrypted files.')
    print('Archive SHA-256', hashlib.sha256((args.folder / 'owner-18800.sfrappe').read_bytes()).hexdigest())
    if args.out:
        args.out.mkdir(mode=0o700, exist_ok=False)
        for name, data in files.items():
            with (args.out / name).open('xb') as f:
                f.write(data)
        print('Plaintext recovery material written. Keep it private.')


if __name__ == '__main__':
    main()
