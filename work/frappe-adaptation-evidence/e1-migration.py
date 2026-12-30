"""E0-33 rehearsal on a private pair of B01 projects. Never migrate a running site.

Run from the *test* SAURES-CRM-frappe folder with the pinned image and project.
prepare installs the same build with only storage and fresh synthetic fixtures.
rehearse copies that offline seed and runs two migrations on the copy, without
an HTTP listener. The original seed remains available for rollback checks.
"""
import argparse
import fcntl
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import re
import runpy
import secrets
import sys
import tarfile
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
recovery = runpy.run_path(str(HERE / "pre-stage11-recovery.py"))
b01, local, require = (recovery[key] for key in ("b01", "local", "require"))
sql, op = recovery["sql"], recovery["op"]
MARKER = "migration-seed.json"


def emit(event, **fields):
    print(json.dumps(dict(event=event, time=int(time.time()), **fields)), flush=True)


def check_storage(engine, record, *, bootstrap=False):
    resources = engine.ownership(record)
    ids = b01.verify_storage(resources, record)
    require(len(resources["container"]) == 3 and ids.keys() == b01.STORAGE.keys(), "Storage only")
    networks = resources["network"]
    prefix = record["project"] + "_"
    require(len(networks) == 1 and networks[0]["Name"] == prefix + "local"
            and networks[0]["Internal"] is True, "Internal network only")
    # Compose creates sites and logs only at the first one-shot ops run.
    expected = ("db-data", "db-secret", "redis-queue")
    if not bootstrap:
        expected += ("sites", "logs")
    require(len(resources["volume"]) == len(expected)
            and {v["Name"] for v in resources["volume"]} == {prefix + v for v in expected},
            "Unexpected rehearsal volumes")
    for item in resources["container"]:
        require(not item["HostConfig"]["PortBindings"] and
                set(item["NetworkSettings"]["Networks"]) == {record["project"] + "_local"},
                "Exposed rehearsal container")
    return ids


def active_site(image, project):
    directory = local.checked(local.STATE / ("b01-" + image[7:19]))
    engine = recovery["BackupDocker"](directory)
    for digest in (image, b01.DB, b01.REDIS):
        require(engine.image(digest)["Id"] == digest, "Missing local image")
    owner = local.read_json(directory / "owner.json")
    require(owner.get("image_id") == image and owner.get("project") == project and
            owner.get("kind") == "b01" and owner.get("stage") == "ready" and
            owner.get("restricted") is True and b01.PORT == 18811, "Unexpected test site")
    return b01.verify_inventory(engine.ownership(owner), owner)


@contextmanager
def disposable(lock, label, excluded):
    folder = local.checked(local.STATE / ("e033-" + label + "-" + secrets.token_hex(8)))
    folder.mkdir(mode=0o700)
    engine = b01.Docker(folder)
    owner = local.new_record(engine, lock, folder / "owner.json", "b01")
    require(owner["project"] not in excluded, "Reused project")
    emit(label, project=owner["project"], directory=folder.name)
    try:
        local.bootstrap_db(engine, owner, lock)
        ids = check_storage(engine, owner, bootstrap=True)
        yield engine, owner, ids
    finally:
        local.stop(engine, owner)
        local.stopped(engine, owner)
        emit("stopped", project=owner["project"])


def prepare(lock, project):
    with disposable(lock, "seed", {project}) as (engine, owner, ids):
        local.ops(engine, owner, lock, "init", secrets.token_urlsafe(32).encode())
        require(check_storage(engine, owner) == ids, "Seed storage changed")
        emit("installed")
        script = """
import hashlib, sys, secrets
sys.path.insert(0, "/opt/saures")
import ops
config = ops.verify_marker()
if config.get("saures_b01") or ops.SITE != "saures-test.localhost":
    raise ValueError("Fresh, disconnected site required")
tag = "qa11" + secrets.token_hex(4)
password = secrets.token_urlsafe(32)
config.update(saures_b01=1, saures_telephony_network=0, saures_migration_seed=hashlib.sha256(ops.owner().encode()).hexdigest(),
              saures_migration_tag=tag)
ops.write_json(ops.SITE_DIR/"site_config.json", config)
"""
        result = op(engine, owner, lock, script + (HERE / "pre-stage11-fixtures.py").read_text())
        require(any(line.startswith(b'QA11 {') for line in result.splitlines()), 'Incomplete fixtures')
        require(check_storage(engine, owner) == ids, "Seed storage changed")
        local.save_new(engine.directory / MARKER, dict(image=lock["app_id"], project=project,
                       seed=owner["project"], storage=ids))
        emit("seed_ready", directory=engine.directory.name)


def seed_project(name, lock, project):
    require(re.fullmatch(r"e033-seed-[a-f0-9]{16}", name), "Expected seed directory")
    folder = local.checked(local.STATE / name)
    engine = b01.Docker(folder)
    record = local.read_json(folder / "owner.json")
    marker = local.read_json(folder / MARKER)
    require(record.get("stage") == "provisioning" and record["kind"] == "b01"
            and record["image_id"] == lock["app_id"] and record["project"] != project
            and marker == dict(image=lock["app_id"], project=project, seed=record["project"],
                               storage=check_storage(engine, record)), "Unexpected seed")
    local.stopped(engine, record)
    return engine, record


def probe(engine, record, lock, script, stage, *, timeout=480):
    # No framework output or exception text in diagnostic records.
    wrapped = f"""
import json, traceback
try:
    exec(compile({script!r}, "<rehearsal>", "exec"), {{"__name__": "__main__"}})
except (Exception, SystemExit) as exc:
    print(json.dumps(dict(probe_error=type(exc).__name__,
                     lines=[frame.lineno for frame in traceback.extract_tb(exc.__traceback__)[-6:]])))
"""
    raw = op(engine, record, lock, wrapped, timeout=timeout)
    result = json.loads(raw.splitlines()[-1])
    if "probe_error" in result:
        emit("probe_failed", stage=stage, error=result["probe_error"], lines=result["lines"])
        raise RuntimeError("Rehearsal probe failed")
    return result


def inventory(engine, record, lock, clone):
    inputs = (HERE / "e1-migration-site.py").read_text()
    check = (HERE / "e1-connector-check.py").read_text()
    script = inputs + "\ninspect_copy(" + repr(check) + ", " + repr(clone) + ")\n"
    report = probe(engine, record, lock, script, "contract")
    rows = probe(engine, record, lock, recovery["INVENTORY"], "inventory")
    minimum = {"User": 4, "Has Role": 3, "CRM Deal": 2, "CRM Lead": 1, "CRM Task": 1,
               "Saures Counterparty": 2, "Contact": 2, "Communication": 1, "File": 1,
               "private/files": 1, "Saures Messenger Message": 3, "Saures Messenger Dialog": 3,
               "decoded_audio": 1, "qa_cards": 2, "qa_events": 27}
    for key, count in minimum.items():
        require(rows[key][0] >= count, "Missing fixtures: " + key)
    return dict(rows=rows, contract=report)


def compare(expected, actual, phase):
    changed = [key for key, value in expected["rows"].items() if actual["rows"].get(key) != value]
    require(not changed, "Changed groups: " + ", ".join(changed))
    require(expected == actual, "Hook or permission drift")
    emit(phase, matched=len(actual["rows"]), roles=True, hooks=True, gateway=False)


def rehearse(name, lock, project):
    seed, record = seed_project(name, lock, project)
    try:
        local.db_start(seed, record, lock)
        database = check_storage(seed, record)["db"]
        baseline = inventory(seed, record, lock, False)
        emit("baseline", counts={key: row[0] for key, row in baseline["rows"].items()},
             contract=baseline["contract"])
        files = op(seed, record, lock, recovery["SNAPSHOT"])
        with tarfile.open(fileobj=io.BytesIO(files)) as archive:
            cfg = json.load(archive.extractfile(recovery["CONFIG"]))
        db = cfg["db_name"]
        require(db == "saures_test_" + record["token"][:12] and (cfg.get("db_user") or db) == db
                and re.fullmatch("[a-zA-Z0-9]+", cfg["db_password"]), "Wrong disposable database")
        dump = sql(seed, database, b"", 'mariadb-dump --defaults-extra-file="$cnf" '
                   '--single-transaction --quick --skip-lock-tables --hex-blob --databases '+db)
        require(0 < len(dump) <= local.MAX_PAYLOAD, "Empty or oversized seed")
        emit("snapshot", bytes=len(dump), sha256=hashlib.sha256(dump).hexdigest())
        with disposable(lock, "copy", {project, record["project"]}) as (target, dst, ids):
            sql(target, ids["db"], dump)
            op(target, dst, lock, recovery["RESTORE"], files)
            require(check_storage(target, dst) == ids, "Restored storage changed")
            emit("restored")
            sql(target, ids["db"], f"CREATE USER '{db}'@'%' IDENTIFIED BY '{cfg['db_password']}';"
                                   f"GRANT ALL ON `{db}`.* TO '{db}'@'%';")
            del cfg, files, dump
            compare(baseline, inventory(target, dst, lock, True), "copied")
            for number in (1, 2):
                require(check_storage(target, dst) == ids, "Copy changed")
                script = (HERE / "e1-migration-site.py").read_text() + "\nmigrate_copy()\n"
                started = time.monotonic()
                result = probe(target, dst, lock, script, "migration", timeout=600)
                emit("migration", number=number, elapsed_s=round(time.monotonic()-started, 2), **result)
                require(result["completed"] is True, "Migration did not complete")
                compare(baseline, inventory(target, dst, lock, True), "after_" + str(number))
        compare(baseline, inventory(seed, record, lock, False), "fallback_seed")
    finally:
        local.stop(seed, record)
        local.stopped(seed, record)
        emit("stopped", project=record["project"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--project", required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--prepare", action="store_true")
    action.add_argument("--rehearse", metavar="SEED")
    args = parser.parse_args()
    require(__debug__ and re.fullmatch("sha256:[a-f0-9]{64}", args.image)
            and re.fullmatch("saures-frappe-[0-9a-f]{12}", args.project), "Expected pinned B01")
    os.umask(0o077)
    lock = dict(app_id=args.image, app_tag=args.image)
    # Only B01 inventory reads need its lifecycle lock. Serialize the offline
    # copies independently to keep the B01 shortcut available during migration.
    path = local.checked(local.STATE / "e033.lock")
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+b"):
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with local.operation_lock():
            live = active_site(args.image, args.project)
        emit("verified", project=args.project, image=args.image)
        try:
            if args.prepare:
                prepare(lock, args.project)
            else:
                rehearse(args.rehearse, lock, args.project)
        finally:
            with local.operation_lock():
                require(active_site(args.image, args.project) == live, "B01 changed during rehearsal")
            emit("checked_live", live_unchanged=True)
        emit("finished")


if __name__ == "__main__":
    main()
