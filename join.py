"""Join seven downloaded parts, checking the SHA-256 of each and of the result."""
from pathlib import Path
from hashlib import sha256
import os

root = Path(__file__).resolve().parent
name = 'SAURES-CRM-Mac-20261230.tar.gz.aes'
expected = '22be62a2907dfdd7b58965a66d0749c0b4c84f836cb01d2118c5a7573c6ada01'
target = root / name
parts = (root / 'SHA256SUMS').read_text(encoding='ascii').splitlines()
if len(parts) != 7:
    raise SystemExit('Expected 7 parts')
if target.exists() or target.is_symlink():
    raise SystemExit('Archive already exists')
total = sha256()
os.umask(0o077)
with target.open('xb') as output:
    try:
        for i, row in enumerate(parts, 1):
            checksum, file = row.split('  ', 1)
            if file != name + '.part-%03d' % i:
                raise ValueError('Unexpected part name')
            digest = sha256()
            with (root / file).open('rb') as source:
                for block in iter(lambda: source.read(4 * 1024 * 1024), b''):
                    digest.update(block)
                    total.update(block)
                    output.write(block)
            if checksum != digest.hexdigest():
                raise ValueError(file + ' failed verification. Run git lfs pull and retry.')
        if output.tell() != 3410432028 or total.hexdigest() != expected:
            raise ValueError('Archive verification failed')
        output.flush()
        os.fsync(output.fileno())
    except BaseException:
        target.unlink(missing_ok=True)
        raise
print('Verified SHA-256', total.hexdigest())

