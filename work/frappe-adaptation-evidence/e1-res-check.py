"""Offline RES-02 checks on a private copy of one encrypted synthetic B01 archive."""
import gzip
import json
import os
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory
import time

sys.path.insert(0, str(Path("infra").resolve()))
import b01_archive as archive
import local


def rejected(check, *args):
    try:
        check(*args)
    except (ValueError, local.Blocked):
        return True
    raise RuntimeError("Incomplete recovery generation accepted")


def check(image, snapshot):
    if not __debug__ or not re.fullmatch("sha256:[0-9a-f]{64}", image):
        raise ValueError("Exact image required")
    folder = local.checked(local.STATE / ("b01-" + image[7:19]))
    owner = local.read_json(folder / "owner.json")
    if owner["kind"] != "b01" or owner["stage"] != "ready" or owner["image_id"] != image:
        raise ValueError("Wrong B01")
    lock = dict(app_id=image, app_tag=image)
    source, = [p for p in folder.glob("restore-*") if (p / "capture.bin").is_file()
               and archive.capture_lock(p, lock)["snapshot"] == snapshot]
    parts, start, cutoff = archive.read_parts(source, lock)
    replay = archive.unpack(parts["binlog"])
    # Deliberately remove a whole segment or a transaction in memory only.
    split = replay.index(b"\tRotate to ")
    row = replay.index(b"\tGTID ", split)
    resume = replay.index(b"\nCOMMIT", row)
    refused = {}
    result = dict(image=image, snapshot=start, cutoff=cutoff, rejected=refused,
                  sizes={k: len(v) for k, v in parts.items()},
                  segments=replay.count(b"\tStart: binlog "), transactions=replay.count(b"\tGTID "))
    for label, broken in (("missing_second_segment", replay[:split]),
                          ("missing_transaction", replay[:row] + replay[resume:])):
        refused[label] = rejected(archive.verify_replay, dict(parts, binlog=gzip.compress(broken)))
    # The external key remains in the vault. Only ciphertext and capture times are copied.
    files = [local.checked(source / (name + ".sfrappe")) for name in archive.PARTS]
    files.append(local.checked(source / "capture.bin"))
    before = [local.digest(p) for p in files]
    with TemporaryDirectory(dir=local.STATE, prefix=".res-check-") as tmp:
        root = Path(tmp)
        copy = root / source.name
        copy.mkdir(mode=0o700)
        for path in files:
            shutil.copyfile(path, copy / path.name)
        assert archive.read_parts(copy, lock) == (parts, start, cutoff)
        checked = int(time.time())
        due = archive.deadlines(root, image)
        if checked >= start + 900:
            assert due == (0, 0)
        result.update(checked=checked, deadlines_after_copy=due)
        log = copy / "binlog.sfrappe"
        payload = log.read_bytes()
        log.unlink()
        refused["missing_binlog"] = rejected(archive.read_parts, copy, lock)
        log.write_bytes(payload[:-1] + bytes([payload[-1] ^ 1]))
        refused["damaged_binlog"] = rejected(archive.read_parts, copy, lock)
        log.write_bytes(payload)
        assert archive.read_parts(copy, lock) == (parts, start, cutoff)
    assert before == [local.digest(p) for p in files]
    result.update(original_unchanged=True, copy_removed=not root.exists())
    return result


if __name__ == "__main__":
    os.umask(0o077)
    image, snapshot = sys.argv[1:]
    print(json.dumps(check(image, int(snapshot)), indent=2))
