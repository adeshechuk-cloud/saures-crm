"""Local synthetic B01 restore checks. Keep each rehearsal key outside the repo."""
import os
from pathlib import Path
import re
import secrets
import stat
import struct
import time

import local

PARTS = ("files", "rdb", "dump", "binlog")


def key_file(archive):
    if not re.fullmatch('restore-[0-9a-f]{10}', archive.name):
        raise ValueError("Invalid rehearsal directory")
    vault = Path.home() / ".saures-b01-keys"
    vault.mkdir(mode=0o700, exist_ok=True)
    if vault.resolve() != vault or vault.stat().st_uid != os.getuid() or vault.stat().st_mode & 0o077:
        raise ValueError("Require a private rehearsal key directory")
    return vault / archive.name


def capture_lock(archive, lock):
    with local.checked(archive / "capture.bin").open("rb") as f:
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
    return result, lock["snapshot"], lock["cutoff"]


def deadlines(folder, image):
    # A complete set, one image and one key are required. Never combine generations.
    lock = dict(app_id=image, app_tag=image)
    candidates = sorted((p for p in folder.glob("restore-*") if not p.is_symlink()),
                        key=lambda p: p.stat().st_mtime, reverse=True)
    now = int(time.time())
    for archive in candidates:
        try:
            mtimes = [int((archive / (n + ".sfrappe")).stat().st_mtime) for n in PARTS]
            if max(mtimes) > now or min(mtimes) + 900 < now:
                continue
            _, snapshot, cutoff = read_parts(archive, lock)
            if snapshot + 900 > time.time():
                return snapshot + 900, cutoff + 900
        except (OSError, ValueError, local.Blocked):
            continue
    return 0, 0
