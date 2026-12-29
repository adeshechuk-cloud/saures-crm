#!/bin/bash
# Inside the isolated util-linux VM runner, as nobody. Write only to a new directory.
set -euo pipefail
umask 077
test "$(id -u)" = 65534
cd /full
sha256sum -c - <<'CHECK'
07258de0c059666e2a23776556854cc5d901853bd77ca04ee07115be4c081813  init
551b30420b2748c20decd232825bd9d40ed3222227719abb480f23c9775d6974  blank.gz
6e571b30ca2dee3ec868c8515ddd6a66bc60d2f2ed16f7b83c4aca02950f2597  /kernel/boot/vmlinuz-6.1.0-59-cloud-amd64
bd4e5816794dfeff2ba90944e4622b12a6ebceb1ee193c4c0e2811a679ca1337  /data/clean.cpio.gz
CHECK
work=$(mktemp -d /tmp/util-capacity.XXXXXXXX)
echo "$work"
cd "$work"
# Preserve the block size. Increase both block and inode capacity for cumulative dumps.
truncate -s 320M blank
/sbin/mke2fs -q -t ext4 -b 4096 -N 98304 -m 5 -U 17cfb398-b13d-4dfe-b9bd-c6c5a910025d blank
gzip -n -1 -c blank > blank.gz
python3 -B - <<'PY'
from pathlib import Path
import gzip, json, struct, tarfile

def capacity(filename):
    with gzip.open(filename) as src:
        sb = src.read(2048)[1024:]
    assert sb[56:58] == b"\x53\xef"
    inodes, blocks, reserve, free, slots = struct.unpack_from("<5I", sb)
    assert 1024 << struct.unpack_from("<I", sb, 24)[0] == 4096
    return dict(inodes=inodes, free_inodes=slots, blocks=blocks,
                usable_blocks=free-reserve, reserved_blocks=reserve)

paths = set()
blocks = 0
parts = sorted(Path('/full/tmp/testonly/tests/ts/lscpu/dumps').glob('*.tar.gz'))
for part in parts:
    with tarfile.open(part, 'r|gz') as archive:
        for m in archive:
            if m.name in paths:
                continue
            paths.add(m.name)
            if not (m.issym() or m.islnk()):
                blocks += max(1, (m.size + 4095)//4096)
before, after = capacity('/full/blank.gz'), capacity('blank.gz')
assert len(parts) == 22 and len(paths) == 39056 and blocks == 38118
assert before['free_inodes'] < len(paths) < after['free_inodes'] // 2
assert before['usable_blocks'] < blocks < after['usable_blocks'] * 2 // 3
print(json.dumps(dict(before=before, after=after, dumps=len(parts), paths=len(paths),
                      estimated_blocks=blocks)))
PY
sed -e 's/rd_size=131072$/rd_size=327680/' \
    -e '/^grep \/dev\/ram /a busybox df -k /tmp/testonly/tests/output' \
    -e '/^rc=\$?/a busybox df -k /tmp/testonly/tests/output' /full/init >init
grep -q 'rd_size=327680$' init
grep -qF -- '--nonroot --show-diff --verbose --parallel=2' init
chmod 755 init
# Linux initramfs accepts concatenated archives. Override only the blank disk and init.
printf 'init\nblank.gz\n' | cpio -o --owner=0:0 -H newc | gzip -n -1 >overlay.gz
cp /data/clean.cpio.gz corrected.cpio.gz
truncate -s "$(( ($(stat -c %s corrected.cpio.gz) + 3) / 4 * 4 ))" corrected.cpio.gz
cat overlay.gz >>corrected.cpio.gz
sha256sum init blank.gz overlay.gz corrected.cpio.gz > inputs.sha256
cat inputs.sha256
