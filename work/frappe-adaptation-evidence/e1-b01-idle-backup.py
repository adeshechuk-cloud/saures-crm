"""One local synthetic B01 backup cycle without stopping writers.

A quiet interval is mandatory. Reject any observed change instead of blocking
the site. This command never installs a timer or replaces earlier generations.
"""
import argparse
from contextlib import ExitStack, contextmanager
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import time


HERE = Path(__file__).resolve().parent
lab = runpy.run_path(str(HERE / "e1-migration.py"))
r, b01, local, require = (lab[key] for key in ("recovery", "b01", "local", "require"))
archive = r["b01_archive"]


def stable_inventory(source, record):
    resources = source.ownership(record)
    ids = b01.verify_inventory(resources, record)
    starts = {}
    for row in resources["container"]:
        state = row["State"]
        require(state["Running"] and state["Status"] == "running" and not state["Paused"]
                and not state["Restarting"] and state["StartedAt"], "Unstable service")
        starts[row["Id"]] = state["StartedAt"]
    return ids, starts


def capture(source, record, lock, *, origin=None, pin=None, scheduled=False):
    require(b01.PORT == 18811 and b01.SITE == "saures-test.localhost"
            and record["kind"] == "b01" and record["stage"] == "ready" and record["restricted"] is True
            and record["image_id"] == lock["app_id"] == lock["app_tag"]
            and source.directory == local.checked(local.STATE / ("b01-" + lock["app_id"][7:19])),
            "Only the ready local B01 is eligible")
    require(type(scheduled) is bool and (not scheduled or (origin is not None and pin is not None)),
            "Scheduled capture requires a verified source and receipt")
    ids, starts = stable_inventory(source, record)
    require(origin is None or origin == (ids, starts), "Source changed before capture")
    db, queue = ids["db"], ids["redis-queue"]
    name = "saures_test_" + record["token"][:12]

    def position():
        return r["sql"](source, db, "SHOW MASTER STATUS;", timeout=12).split()[:2]

    def files():
        data = r["op"](source, record, lock, r["SNAPSHOT"], timeout=45)
        cfg = archive.site_config(data)
        require(cfg["saures_local_owner"] == record["token"] and cfg["db_name"] == name,
                "Unexpected backup site")
        return data

    def idle():
        if not r["pending_probe"](source, queue, draining=True):
            raise Busy("Queue active")

    idle()
    snapshot = int(time.time())
    initial = position()
    first = files()
    idle()
    db_dump = r["database_dump"](source, db, name, timeout=60)
    suffix, offset, _ = archive.checkpoint(db_dump)
    if initial != [b"b01-bin." + suffix, offset]:
        raise Busy("Database changed during dump")
    idle()
    rdb = r["queue_snapshot"](source, queue, timeout=15, check=True)
    idle()
    # Only the gzip header timestamp is expected to vary.
    if archive.unpack(first) != archive.unpack(files()) or initial != position():
        raise Busy("Data changed during capture")
    idle()
    require(stable_inventory(source, record) == (ids, starts)
            and local.read_json(source.directory / "owner.json") == record, "B01 changed during capture")
    parts = dict(files=first, rdb=rdb, dump=gzip.compress(db_dump))
    # Publish from a new capture only. Historical trials stay invisible to freshness checks.
    destination = source.directory
    if not scheduled:
        destination = local.checked(source.directory / "idle-trials")
        destination.mkdir(mode=0o700, exist_ok=True)
    name = archive.publish_backup(destination, lock, parts, snapshot)
    folder, recovered, base, end = archive.read_snapshot(
        destination, lock["app_id"], snapshot, backup_only=True, owner=record["token"])
    require((folder.name, recovered, base, end) == (name, parts, snapshot, snapshot), "Read-back mismatch")
    if pin is not None:
        pin.update(archive=name, snapshot=snapshot,
                   backup_sha256={k: hashlib.sha256(v).hexdigest() for k, v in parts.items()})
    return dict(snapshot=snapshot, backup_due=snapshot + archive.FRESH_SECONDS, read_back=True,
                services=len(ids), starts_unchanged=True, sizes={k:len(v) for k,v in parts.items()})


class Busy(Exception):
    """Retry only a known interruption to an otherwise eligible capture."""


@contextmanager
def cycle_lock(scheduled):
    # A concurrent status probe must not invalidate an otherwise fresh snapshot.
    with ExitStack() as stack:
        for attempt in range(13):
            try:
                stack.enter_context(local.operation_lock())
                break
            except local.Blocked as error:
                if not scheduled or str(error) != "another local operation is active" or attempt == 12:
                    raise
                time.sleep(5)
        yield


def cycle(image, project, *, on_ready=None, scheduled=False):
    require(type(scheduled) is bool and (not scheduled or callable(on_ready)),
            "Scheduled archive must be independently checked")
    require(__debug__ and local.INFRA == Path.cwd() / "infra" and re.fullmatch("sha256:[a-f0-9]{64}", image)
            and re.fullmatch("saures-frappe-[0-9a-f]{12}", project), "Exact B01 identity required")
    lock = dict(app_id=image, app_tag=image)
    source = r["BackupDocker"](local.checked(local.STATE / ("b01-" + image[7:19])))
    with cycle_lock(scheduled):
        lab["active_site"](image, project)
        record = local.read_json(source.directory / "owner.json")
        require(record["project"] == project and record["image_id"] == image, "Unexpected source")
        origin = stable_inventory(source, record)
        r["op"](source, record, lock, b01.CHECK, timeout=60)
    pin = {} if on_ready is not None else None
    for attempt in range(1, 5):
        with cycle_lock(scheduled):
            require(local.read_json(source.directory / "owner.json") == record
                    and stable_inventory(source, record) == origin, "Changed source")
            try:
                backup = capture(source, record, lock, origin=origin, pin=pin, scheduled=scheduled)
                break
            except Busy:
                if attempt == 4:
                    raise
        time.sleep(8)
    print(json.dumps(dict(event="snapshot", trial=not scheduled, attempt=attempt, **backup)), flush=True)
    # A quiet application may have no new binlog entries yet. Do not invent a write.
    for poll in range(1, 9):
        with cycle_lock(scheduled):
            require(local.read_json(source.directory / "owner.json") == record
                    and stable_inventory(source, record) == origin, "Changed source")
            try:
                info = r["archive_binlog"](source, record, lock, backup["snapshot"], trial=not scheduled)
            except ValueError as exc:
                if str(exc) != "No bounded binlog range" or poll == 8:
                    raise
            else:
                require(stable_inventory(source, record) == origin and info["read_back"]
                        and info["transactions"] > 0 and time.time() < backup["backup_due"], "Incomplete cycle")
                r["wait_ping"](source.directory, timeout=8, attempts=3)
                require(stable_inventory(source, record) == origin
                        and local.read_json(source.directory / "owner.json") == record
                        and time.time() < min(backup["backup_due"], info["binlog_due"]), "Stale cycle")
                if on_ready is not None:
                    # Pin the exact generation here. Restore only after cycle releases this lock.
                    on_ready(source, record, origin, pin, info)
                return dict(event="complete", poll=poll, https=True, trial=not scheduled,
                            **{k:info[k] for k in ("snapshot","cutoff","binlog_due","segments","transactions","read_back")})
        time.sleep(20)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--project", required=True)
    os.umask(0o077)
    print(json.dumps(cycle(**vars(parser.parse_args()))))
