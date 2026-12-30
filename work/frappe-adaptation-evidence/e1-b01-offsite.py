"""Rehearse a returned sealed B01 export. Only an internal disposable copy is started."""
import argparse
from contextlib import redirect_stdout
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import runpy
from tempfile import TemporaryDirectory
import time
from zipfile import ZIP_STORED, ZipFile

HERE = Path(__file__).resolve().parent
replay = runpy.run_path(str(HERE / "e1-b01-restore.py"))
archive, local, b01, require = (replay[k] for k in ("archive", "local", "b01", "require"))


def extract(stream, folder, receipt):
    names = ["capture.bin", *(x+".sfrappe" for x in archive.BACKUP_PARTS),
             f"binlog-{receipt['cutoff']}.sfrappe"]
    members = [folder.name + "/" + name for name in names]
    sums = receipt["files_sha256"]
    with ZipFile(stream) as z:
        require(z.namelist() == members and set(sums) == set(members) and json.loads(z.comment) == sums,
                "Unexpected bundle members")
        for name, info in zip(names, z.infolist(), strict=True):
            require(info.compress_type == ZIP_STORED and 0 < info.file_size <= local.MAX_PAYLOAD + 128
                    and info.compress_size == info.file_size, "Invalid stored part")
            data = z.read(info)
            require(sha256(data).hexdigest() == sums[info.filename] and
                    (len(data) == 16 if name == "capture.bin" else data.startswith(local.MAGIC)), "Changed part")
            with (folder / name).open("xb") as f:
                f.write(data)


def rehearse(image, project, bundle, receipt, digest):
    require(__debug__ and local.INFRA == Path.cwd() / "infra" and b01.PORT == 18811
            and b01.SITE == "saures-test.localhost" and re.fullmatch("sha256:[a-f0-9]{64}", image)
            and re.fullmatch("saures-frappe-[0-9a-f]{12}", project), "Wrong site")
    start = time.monotonic()
    report = json.loads(local.checked(receipt).read_bytes())
    name, base, end = report["archive"], report["snapshot"], report["cutoff"]
    require(re.fullmatch("backup-[0-9a-f]{10}", name) and 0 < base <= end <= time.time()
            and report["sealed"] is True and report["authenticated"] is True and re.fullmatch("[a-f0-9]{64}", digest)
            and report["sha256"] == digest and 0 < report["bytes"] == local.checked(bundle).stat().st_size
            <= local.MAX_PAYLOAD, "Invalid export receipt")
    payload = bundle.read_bytes()
    require(sha256(payload).hexdigest() == digest, "Wrong return checksum")
    lock = dict(app_id=image, app_tag=image)
    with TemporaryDirectory(dir=local.checked(local.STATE), prefix=".returned-") as tmp:
        parent = Path(tmp)
        folder = parent / name
        folder.mkdir(mode=0o700)
        # Reuse the local archive API and its owner checks. Never use local snapshot parts.
        with BytesIO(local.unseal(payload, archive.read_key(folder), dict(lock, archive=name, part="bundle"))) as z:
            extract(z, folder, report)
        original = json.loads((HERE / "e1-b01-closure-20261230.json").read_bytes())["backup"]["restore"]["events"]
        capture, = [e for e in original if e["event"] == "verified_backup" and e["snapshot"] == base
                    and e["cutoff"] == end]
        applied, = [e for e in original if e["event"] == "journal_applied"]
        require(original[-1]["event"] == "finished" and any(e["event"] == "compared" and e["groups"] == 24
                for e in original), "Incomplete historical control")
        proof = {}

        def check(selected, owner, live):
            require(not proof and owner["project"] == project and owner["restricted"] is True and len(live) == 8
                    and selected["archive"] == name and (selected["snapshot"], selected["cutoff"]) == (base, end)
                    and selected["transactions"] == capture["transactions"] > 0
                    and selected["final_sequence"] == applied["final_sequence"]
                    and all(selected[k] == capture[k] for k in ("backup_sha256", "journal_sha256")),
                    "Wrong return generation")
            proof.update(selected)

        result = replay["restore"](lock, project, base, end, trial=True, verify_trial=check, detached=parent)
        differences = result["live_differences"]
        require(proof and type(differences) is int and 0 <= differences <= 24
                and result == dict(groups=24, queue_idle=True, backend_http=200,
                live_differences=differences, reference_stopped=True,
                copy_stopped=True, final_sequence=proof["final_sequence"]), "Incomplete recovery")
    require(not parent.exists() and sha256(bundle.read_bytes()).hexdigest() == digest, "Return changed")
    return dict(event="returned_verified", sha256=digest, bytes=len(payload), parts=5, trial=True, promoted=False,
                snapshot=base, cutoff=end, transactions=proof["transactions"], seconds=round(time.monotonic()-start, 3),
                **result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("image", "project", "digest", "bundle", "receipt"):
        parser.add_argument("--"+key, type=Path if key in {"bundle", "receipt"} else str, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        with redirect_stdout(None):
            result = rehearse(**vars(args))
    except Exception as exc:
        import traceback
        frames = [f.lineno for f in traceback.extract_tb(exc.__traceback__) if Path(f.filename).parent == HERE]
        print(json.dumps(dict(event="returned_failed", error=type(exc).__name__, lines=frames)))
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
