"""Local synthetic 18811 only. One no-downtime cycle or a per-user launchd plist."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import plistlib
import re
import runpy
import shutil
import stat
import sys
import tempfile
import time
from contextlib import contextmanager

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SITE = ROOT / "stand-18811/SAURES-CRM-frappe"
STATE = ROOT / "results/stage-5.1/scheduled"
LABEL = "ru.saures.b01.backup.18811"
INTERVAL = 480
# Never remove a generation or key. Stop with a visible error before consuming reserves.
MAX_COUNT = 6000
MAX_BYTES = 6 * 1024**3
RESERVE = 5 * 1024**3


def require(condition):
    if not condition:
        raise ValueError("Invalid B01 scheduling contract")


def validate(image, project):
    require(__debug__ and Path.cwd() == SITE and SITE.resolve() == SITE
            and re.fullmatch("sha256:[0-9a-f]{64}", image)
            and re.fullmatch("saures-frappe-[0-9a-f]{12}", project))


def plist(image, project):
    validate(image, project)
    runner = ROOT / "venv/bin/python"
    require(runner.is_file())
    return dict(Label=LABEL, WorkingDirectory=str(SITE),
                ProgramArguments=[str(runner), "-I", "-B", str(Path(__file__).resolve()),
                                  "--image", image, "--project", project],
                EnvironmentVariables={"PATH": str(Path.home()/".docker/bin") + ":/usr/bin:/bin:/usr/sbin:/sbin"},
                StartInterval=INTERVAL, RunAtLoad=True, ProcessType="Background", Umask=0o077)


@contextmanager
def exclusive(folder):
    require(folder.resolve() == folder)
    folder.mkdir(mode=0o700, exist_ok=True)
    info = folder.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077)
    with os.fdopen(os.open(folder / "cycle.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+b") as f:
        info = os.fstat(f.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid()
                and not info.st_mode & 0o077)
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def capacity(source, max_payload):
    used = count = 0
    for generation in source.glob("backup-*"):
        require(not generation.is_symlink() and generation.is_dir())
        count += 1
        for item in generation.iterdir():
            info = item.lstat()
            require(stat.S_ISREG(info.st_mode))
            used += info.st_size
    budget = 4 * (max_payload + 128) + 16
    if count >= MAX_COUNT or used + budget > MAX_BYTES or shutil.disk_usage(source).free < RESERVE + budget:
        raise OSError("Capacity limit")


def run(image, project):
    idle = runpy.run_path(str(HERE / "e1-b01-idle-backup.py"))
    check = runpy.run_path(str(HERE / "e1-b01-continuity.py"))
    local = idle["local"]
    folder = local.checked(local.STATE / ("b01-" + image[7:19]))
    owner = local.read_json(folder / "owner.json")
    require(owner["image_id"] == image and owner["project"] == project and owner["kind"] == "b01"
            and owner["stage"] == "ready" and owner["restricted"] is True
            and re.fullmatch("[a-f0-9]{64}", owner["token"]))
    capacity(folder, local.MAX_PAYLOAD)
    receipt = {}

    def verify(source, record, origin, pin, info):
        require(source.directory == folder and record == owner and pin["snapshot"] == info["snapshot"]
                and pin["archive"] == info["archive"] and info["source"] == project and info["image"] == image)
        digest = check["fingerprint"](folder, record, pin["snapshot"], info["cutoff"])
        pair = check["inspect_pair"](image, project, snapshot=pin["snapshot"], cutoff=info["cutoff"],
                                     pair_sha256=digest)
        require(pair["current"] and pair["pinned"] and not pair["alerts"]
                and pair["backup_due"] == pair["binlog_due"] == pin["snapshot"] + 900)
        receipt.update(snapshot=pin["snapshot"], expires=pair["backup_due"], cutoff=info["cutoff"],
                       pair_sha256=digest, transactions=info["transactions"])

    result = idle["cycle"](image, project, on_ready=verify, scheduled=True)
    now = int(time.time())
    require(result["event"] == "complete" and result["trial"] is False and result["https"]
            and result["read_back"] and receipt["snapshot"] == result["snapshot"]
            and receipt["cutoff"] == result["cutoff"] and receipt["cutoff"] <= now < receipt["expires"])
    return dict(receipt, last_success=now)


def publish(path, data):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        json.dump(data, f, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def execute(image, project, folder):
    validate(image, project)
    with exclusive(folder):
        path = folder / "status.json"
        data = dict(ok=False, image=image, project=project, trial=False, accepted=False,
                    last_success=0, snapshot=0, expires=0, error=None)
        try:
            if path.exists() or path.is_symlink():
                info = path.lstat()
                require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                        and info.st_nlink == 1 and not info.st_mode & 0o077 and info.st_size < 4096)
                last = json.loads(path.read_bytes())
                if last["image"] == image and last["project"] == project and last["trial"] is False:
                    for field in ("snapshot", "expires", "last_success"):
                        require(type(last[field]) is int)
                        data[field] = last[field]
            data.update(run(image, project), ok=True)
        except Exception as exc:
            data["error"] = type(exc).__name__
        data["checked"] = int(time.time())
        publish(path, data)
        return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--plist", action="store_true", help="Print XML only. Never install or run a service.")
    args = parser.parse_args()
    os.umask(0o077)
    if args.plist:
        sys.stdout.buffer.write(plistlib.dumps(plist(args.image, args.project)))
        return 0
    try:
        data = execute(args.image, args.project, STATE)
    except Exception as exc:
        print(json.dumps(dict(ok=False, error=type(exc).__name__)))
        return 1
    print(json.dumps(data))
    return 0 if data["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
