"""Local synthetic B01 restore checks. Keep each rehearsal key outside the repo."""
import gzip
import io
import os
from pathlib import Path
import re
import secrets
import stat
import struct
import time
import zlib

import local

PARTS = ("files", "rdb", "dump", "binlog")


def unpack(blob):
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(blob)) as stream:
            data = stream.read(local.MAX_PAYLOAD + 1)
    except (EOFError, OSError, zlib.error) as exc:
        raise ValueError("Invalid compressed SQL") from exc
    if not 0 < len(data) <= local.MAX_PAYLOAD:
        raise ValueError("Invalid SQL size")
    return data


def verify_replay(parts):
    # pre-stage11-recovery.py writes DDL and row 1, rotates, then writes row 2.
    # Only this fenced MariaDB 11.8 B01 rehearsal (domain 0, server 11) is eligible.
    dump = unpack(parts["dump"])
    source = re.findall(rb"(?m)^-- CHANGE MASTER TO MASTER_LOG_FILE='b01-bin\.(\d+)', MASTER_LOG_POS=(\d+);$", dump)
    base = re.findall(rb"(?m)^-- SET GLOBAL gtid_slave_pos='0-11-(\d+)';$", dump)
    if len(source) != 1 or len(base) != 1:
        raise ValueError("Missing or ambiguous dump checkpoint")
    suffix, pos = source[0]
    replay = unpack(parts["binlog"])
    rotate = re.findall(rb"(?m)^#.*\tRotate to (\S+) +pos: (\d+)$", replay)
    next_file = b"b01-bin.%06d" % (int(suffix) + 1)
    if rotate != [(next_file, b"4")]:
        raise ValueError("Discontinuous binlog rotation")
    first, last = replay.split(b"\tRotate to ", 1)
    previous = int(base[0])
    expected = [str(previous + i).encode() for i in (1, 2, 3)]
    for segment, seq in ((first, expected[:2]), (last, expected[2:])):
        events = re.findall(rb"(?m)^#.*\tGTID (\S+) ", segment)
        statements = re.findall(rb"@@session\.gtid_seq_no=(\d+)", segment)
        if (events != [b"0-11-" + n for n in seq] or statements != seq
                or segment.count(b"\tWrite_rows:") != 1 or segment.count(b"\nBINLOG '") != 2
                or segment.count(b"\tStart: binlog ") != 1 or segment.count(b"\nCOMMIT/*!*/;") != 1):
            raise ValueError("Discontinuous binlog transactions")
    if (not re.search(rb"(?m)^# at " + pos + rb"\n#.*\tGTID 0-11-\d+ ddl ", first)
            or re.findall(rb"\tGtid list \[(.*?)\]", last) != [b"0-11-" + expected[1]]
            or b"\n# End of log file\n" not in last):
        raise ValueError("Inconsistent binlog checkpoint")


def key_file(archive):
    if not re.fullmatch('restore-[0-9a-f]{10}', archive.name):
        raise ValueError("Invalid rehearsal directory")
    vault = Path.home() / ".saures-b01-keys"
    vault.mkdir(mode=0o700, exist_ok=True)
    if vault.resolve() != vault or vault.stat().st_uid != os.getuid() or vault.stat().st_mode & 0o077:
        raise ValueError("Require a private rehearsal key directory")
    return vault / archive.name


def capture_lock(archive, lock):
    path = local.checked(archive / "capture.bin")
    if not path.is_file():
        raise ValueError("Invalid recovery timestamp file")
    with path.open("rb") as f:
        raw = f.read(17)
    if len(raw) != 16:
        raise ValueError("Invalid recovery timestamps")
    snapshot, cutoff = struct.unpack(">QQ", raw)
    if not 0 < snapshot <= cutoff <= int(time.time()):
        raise ValueError("Invalid recovery interval")
    return dict(lock, snapshot=snapshot, cutoff=cutoff)


def write_parts(archive, lock, parts, snapshot, cutoff):
    if set(parts) != set(PARTS):
        raise ValueError("Incomplete archive")
    verify_replay(parts)
    with local.checked(archive / "capture.bin").open("xb") as f:
        f.write(struct.pack(">QQ", snapshot, cutoff))
    lock = capture_lock(archive, lock)
    if (lock["snapshot"], lock["cutoff"]) != (snapshot, cutoff):
        raise ValueError("Recovery timestamps changed")
    phrase = secrets.token_urlsafe(32)
    with os.fdopen(os.open(key_file(archive), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as f:
        f.write(phrase)
        f.flush()
        os.fsync(f.fileno())
    for name in PARTS:
        path = local.checked(archive / (name + ".sfrappe"))
        with path.open("xb") as f:
            f.write(local.seal(parts[name], phrase, dict(lock, part=name, archive=archive.name)))
    return phrase


def read_parts(archive, lock):
    lock = capture_lock(archive, lock)
    key = key_file(archive)
    info = key.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Unsafe rehearsal key")
    phrase = key.read_text()
    result = {}
    for name in PARTS:
        path = local.checked(archive / (name + ".sfrappe"))
        if not path.is_file() or path.stat().st_size > local.MAX_PAYLOAD + 128:
            raise ValueError("Invalid archive part")
        result[name] = local.unseal(path.read_bytes(), phrase, dict(lock, part=name, archive=archive.name))
    verify_replay(result)
    return result, lock["snapshot"], lock["cutoff"]


def read_snapshot(folder, image, snapshot):
    """Require exactly one authentic capture, even if neighbours are incomplete."""
    lock = dict(app_id=image, app_tag=image)
    match = None
    for archive in folder.glob("restore-*"):
        try:
            if archive.is_symlink() or not archive.is_dir() or capture_lock(archive, lock)["snapshot"] != snapshot:
                continue
            parts, start, cutoff = read_parts(archive, lock)
        except (OSError, ValueError, local.Blocked):
            continue
        if start != snapshot:
            raise ValueError("Snapshot changed during selection")
        if match is not None:
            raise ValueError("Ambiguous B01 snapshot")
        match = archive, parts, start, cutoff
    if match is None:
        raise ValueError("No valid B01 snapshot")
    return match


def deadlines(folder, image):
    # Rank by capture time, never by the order directories were copied.
    # Only a fully authenticated generation can supply either deadline.
    lock = dict(app_id=image, app_tag=image)
    now = int(time.time())
    candidates = []
    for archive in folder.glob("restore-*"):
        try:
            if archive.is_symlink() or not archive.is_dir():
                continue
            meta = capture_lock(archive, lock)
            if meta["snapshot"] + 900 <= now:
                continue
            mtimes = [int((archive / (n + ".sfrappe")).stat().st_mtime) for n in PARTS]
            if max(mtimes) <= now <= min(mtimes) + 900:
                candidates.append((meta["snapshot"], meta["cutoff"], archive))
        except (OSError, ValueError, local.Blocked):
            continue
    for start, end, archive in sorted(candidates, reverse=True):
        try:
            _, snapshot, cutoff = read_parts(archive, lock)
            if (start, end) == (snapshot, cutoff) and snapshot + 900 > time.time():
                return snapshot + 900, cutoff + 900
        except (OSError, ValueError, local.Blocked):
            continue
    return 0, 0
