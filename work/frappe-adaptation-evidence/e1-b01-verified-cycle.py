"""Capture and rehearse one B01 trial. No scheduling, promotion or official deadlines."""
import argparse
from contextlib import redirect_stdout
import json
import os
from pathlib import Path
import runpy
import time

HERE = Path(__file__).resolve().parent
idle = runpy.run_path(str(HERE / "e1-b01-idle-backup.py"))
replay = runpy.run_path(str(HERE / "e1-b01-restore.py"))
local, require, archive, recovery = (idle[key] for key in ("local", "require", "archive", "r"))


def fresh(proof):
    start, end = proof["snapshot"], proof["cutoff"]
    require(type(start) is int and type(end) is int
            and 0 < start <= end <= time.time() < start + archive.FRESH_SECONDS, "Expired trial")


def online(source, record, origin, *, https=False):
    ids, starts = origin
    require(len(ids) == len(starts) == 8 and set(ids.values()) == starts.keys(), "Incomplete B01")

    def unchanged():
        require(local.read_json(source.directory / "owner.json") == record
                and idle["stable_inventory"](source, record) == origin, "Changed B01")

    unchanged()
    if https:
        recovery["wait_ping"](source.directory, timeout=8, attempts=3)
    require(recovery["pending_probe"](source, ids["redis-queue"]), "Queue not idle")
    unchanged()


def verified_cycle(image, project):
    lock = dict(app_id=image, app_tag=image)
    started = time.monotonic()
    pinned = None

    def read(source, record, snapshot, cutoff):
        proof = {}
        replay["select"](local.checked(source.directory / "idle-trials"), record["token"], lock,
                         snapshot, cutoff, proof=proof)
        return proof

    def pin(source, record, origin, base, info):
        nonlocal pinned
        require(pinned is None and info["source"] == record["project"] == project
                and info["image"] == record["image_id"] == image and info["read_back"] is True
                and base["archive"] == info["archive"] and base["snapshot"] == info["snapshot"],
                "Unexpected trial")
        fresh(info)
        proof = read(source, record, info["snapshot"], info["cutoff"])
        require(all(proof[k] == base[k] for k in ("archive", "snapshot", "backup_sha256"))
                and proof["transactions"] == info["transactions"] > 0, "Trial changed after capture")
        pinned = source, record, origin, proof

    # The callback only reads the trial. cycle and restore each own their lifecycle locks.
    result = idle["cycle"](image, project, on_ready=pin)
    require(pinned is not None and result["event"] == "complete" and result["trial"] is True
            and result["https"] is True and result["read_back"] is True, "Incomplete capture")
    source, record, origin, expected = pinned
    require(all(result[k] == expected[k] for k in ("snapshot", "cutoff", "transactions")), "Trial drift")
    snapshot, cutoff = expected["snapshot"], expected["cutoff"]
    checked = False

    def verify_selected(proof, owner, live):
        nonlocal checked
        require(not checked and proof == expected, "Different restore generation")
        require(owner == record and live == origin[0], "Changed restore source")
        online(source, record, origin)
        fresh(expected)
        checked = True

    restored = replay["restore"](lock, project, snapshot, cutoff, trial=True, exercise=False,
                                 verify_trial=verify_selected)
    require(checked and restored == dict(groups=24, queue_idle=True, backend_http=200,
                                         copy_stopped=True, final_sequence=expected["final_sequence"]),
            "Incomplete rehearsal")
    with local.operation_lock():
        require(read(source, record, snapshot, cutoff) == expected, "Trial changed during restore")
        online(source, record, origin, https=True)
        fresh(expected)
    return dict(event="trial_verified", trial=True, promoted=False, https=True,
                services=8, starts_unchanged=True, seconds=round(time.monotonic() - started, 3),
                **expected, **{k: restored[k] for k in ("groups", "queue_idle", "backend_http", "copy_stopped")})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--project", required=True)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        # Never pass child output, paths, raw data or exception text to the caller.
        with redirect_stdout(None):
            result = verified_cycle(args.image, args.project)
    except Exception as exc:
        print(json.dumps(dict(event="trial_failed", trial=True, promoted=False, error=type(exc).__name__)))
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
