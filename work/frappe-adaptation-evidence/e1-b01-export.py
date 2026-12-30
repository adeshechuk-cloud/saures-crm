"""Export one synthetic B01 backup and journal from its SAURES-CRM-frappe directory.

The four .sfrappe files keep their original encryption. The timestamps, file
names and SHA-256 checksums in the ZIP comment are cleartext metadata. The
original key stays in the local vault and is required for restoration.
Use .sfrappe for a second, authenticated envelope around the entire ZIP.
"""
import argparse
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
import time
from zipfile import ZipFile

sys.path[:0] = [str(Path("infra").resolve()), str(Path(__file__).resolve().parent)]
import b01
import b01_archive as archive
import local


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def round_trip(stream, source, copy, cutoff):
    names = ["capture.bin", *(p + ".sfrappe" for p in archive.BACKUP_PARTS), f"binlog-{cutoff}.sfrappe"]
    sums = {}
    with ZipFile(stream, "w") as bundle:
        for name in names:
            data = local.checked(source / name).read_bytes()
            require(len(data) == 16 if name == "capture.bin" else data.startswith(local.MAGIC),
                    "Unexpected file format")
            member = source.name + "/" + name
            bundle.writestr(member, data)
            sums[member] = sha256(data).hexdigest()
        bundle.comment = json.dumps(sums, sort_keys=True).encode()
    stream.flush()
    os.fsync(stream.fileno())
    with ZipFile(stream) as bundle:
        require(bundle.namelist() == list(sums) and json.loads(bundle.comment) == sums, "Wrong ZIP manifest")
        for name, member in zip(names, sums, strict=True):
            data = bundle.read(member)
            require(sha256(data).hexdigest() == sums[member] and data == local.checked(source / name).read_bytes(),
                    "ZIP read-back mismatch")
            with (copy / name).open("xb") as target:
                target.write(data)
    return sums


def export(image, project, snapshot, cutoff, output):
    require(local.INFRA == Path.cwd() / "infra" and b01.PORT == 18811
            and re.fullmatch("sha256:[a-f0-9]{64}", image)
            and re.fullmatch("saures-frappe-[0-9a-f]{12}", project)
            and 0 < snapshot <= cutoff <= time.time(), "Expected an exact B01 backup")
    state = local.checked(local.STATE)
    folder = local.checked(state / ("b01-" + image[7:19]))
    require(folder.is_dir(), "Missing B01")
    require(output.suffix in (".sfrappe", ".zip"), "Expected .sfrappe or .zip")
    if output.exists() or output.is_symlink():
        raise FileExistsError("Output already exists")
    lock = dict(app_id=image, app_tag=image)
    with local.operation_lock():
        record = local.read_json(folder / "owner.json")
        require(isinstance(record, dict) and record.get("kind") == "b01" and record.get("stage") == "ready"
                and record.get("restricted") is True and isinstance(record.get("token"), str)
                and record.get("image_id") == image and record.get("project") == project
                and re.fullmatch("[a-f0-9]{64}", record["token"]), "Unexpected B01")
        owner = record["token"]
        source, parts, start, end = archive.read_snapshot(folder, image, snapshot, backup_only=True, owner=owner)
        require(start == end == snapshot and archive.part_names(source) == archive.BACKUP_PARTS, "Wrong snapshot")
        tail = archive.read_tail(source, lock, parts, snapshot, cutoff)
        with NamedTemporaryFile(dir=output.parent) as stream:
            with TemporaryDirectory(dir=state, prefix=".export-") as tmp:
                copy = local.checked(Path(tmp) / source.name)
                copy.mkdir(mode=0o700)
                sums = round_trip(stream, source, copy, cutoff)
                require(archive.capture_lock(copy, lock) == dict(lock, snapshot=snapshot, cutoff=snapshot),
                        "Wrong copy interval")
                recovered, first, last = archive.read_parts(copy, lock, owner=owner)
                require((recovered, first, last) == (parts, snapshot, snapshot)
                        and archive.read_tail(copy, lock, recovered, snapshot, cutoff) == tail,
                        "Restored copy mismatch")
            sealed = output.suffix == ".sfrappe"
            if sealed:
                stream.seek(0)
                data = stream.read()
                context = dict(lock, archive=source.name, part="bundle")
                key = archive.read_key(source)
                encrypted = local.seal(data, key, context)
                stream.seek(0)
                stream.write(encrypted)
                stream.truncate()
                stream.flush()
                os.fsync(stream.fileno())
                stream.seek(0)
                require(local.unseal(stream.read(), key, context) == data, "Envelope mismatch")
            stream.seek(0)
            report = dict(archive=source.name, snapshot=snapshot, cutoff=cutoff, files_sha256=sums, sealed=sealed,
                          bytes=os.fstat(stream.fileno()).st_size, sha256=file_digest(stream, "sha256").hexdigest(),
                          authenticated=True)
            require(local.read_json(folder / "owner.json") == record, "B01 changed during export")
            os.link(stream.name, output)  # Atomic publication, also refuses a concurrent creator.
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--snapshot", type=int, required=True)
    parser.add_argument("--cutoff", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    os.umask(0o077)
    print(json.dumps(export(**vars(parser.parse_args()))))
