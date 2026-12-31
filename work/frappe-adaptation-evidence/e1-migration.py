"""E0-33 rehearsal on a private pair of B01 projects. Never migrate a running site.

Run from the *test* SAURES-CRM-frappe folder with the pinned image and project.
prepare installs the same build with only storage and fresh synthetic fixtures.
rehearse copies that offline seed and runs two migrations on the copy, without
an HTTP listener. For RES-02, prepare a second seed, run --stage-replay to
finish its fixture jobs, then --replay to verify a point-in-time restore.
No application listeners are started during either rehearsal.
"""
import argparse
import fcntl
import gzip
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
REPLAY = "res02-seed.json"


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


def candidate_inventory(migrated):
    # Reuse the exact recovery inventory. Before the migration the new application
    # cannot render call history, so verify raw tables and files first.
    source = recovery["INVENTORY"]
    anchor = '    rows[table] = '
    boundary = 'from saures_crm import telephony'
    require(source.count(anchor) == source.count(boundary) == 1, "Inventory contract changed")
    if not migrated:
        source = source.split(boundary)[0] + "print(json.dumps(rows, sort_keys=True))"
    guard = f'    if table == "CRM Call Log":\n        values = legacy_calls(db, values, {migrated!r})\n'
    return (HERE / "e1-migration-site.py").read_text() + "\n" + source.replace(anchor, guard + anchor)


def inventory(engine, record, lock, clone, *, migrated=None):
    inputs = (HERE / "e1-migration-site.py").read_text()
    check = (HERE / "e1-connector-check.py").read_text()
    script = inputs + "\ninspect_copy(" + repr(check) + ", " + repr(clone) + ")\n"
    report = probe(engine, record, lock, script, "contract")
    source = recovery["INVENTORY"] if migrated is None else candidate_inventory(migrated)
    rows = probe(engine, record, lock, source, "inventory")
    if migrated is False:
        return dict(rows=rows, contract=report)
    minimum = {"User": 4, "Has Role": 3, "CRM Deal": 2, "CRM Lead": 1, "CRM Task": 1,
               "Saures Counterparty": 2, "Contact": 2, "Communication": 1, "File": 1,
               "private/files": 1, "Saures Messenger Message": 3, "Saures Messenger Dialog": 3,
               "decoded_audio": 1, "qa_cards": 2, "qa_events": 27}
    for key, count in minimum.items():
        require(rows[key][0] >= count, "Missing fixtures: " + key)
    return dict(rows=rows, contract=report)


def role_digest(engine, record, lock):
    """Compare assignments separately from framework-generated child row metadata."""
    script = recovery["INVENTORY"].split("rows = {}")[0] + """
fields = ("parenttype","parentfield","parent","role","docstatus")
rows = db.sql("SELECT * FROM `tabHas Role`", as_dict=True)
def digest(keys):
    return hashlib.sha256(repr(sorted(tuple(str(row[k]) for k in keys) for row in rows)).encode()).hexdigest()
def by_type(kind):
    return hashlib.sha256(repr(sorted(tuple(str(row[k]) for k in sorted(row)) for row in rows if row["parenttype"]==kind)).encode()).hexdigest()
def protected_row(row):
    mutable = {"name", "creation", "modified"} if row["parenttype"] == "Workspace" else set()
    return repr(sorted((key,value) for key,value in row.items() if key not in mutable))
protected = hashlib.sha256(repr(sorted(map(protected_row, rows))).encode()).hexdigest()
print(json.dumps(dict(count=len(rows), assignments=digest(fields), protected=protected,
                      by_type={kind:by_type(kind) for kind in set(row["parenttype"] for row in rows)},
                      columns={k:digest((*fields,k)) for k in rows[0]})))
"""
    return probe(engine, record, lock, script, "role_digest")


def workspace_only(left, right, baseline, after):
    # A diagnostic second pass is useful for regenerated Workspace rows. It
    # cannot waive the final, byte-for-byte comparison with the original seed.
    changed = {k for k,v in left["columns"].items() if right["columns"].get(k) != v}
    return (left["count"] == right["count"] and left["assignments"] == right["assignments"]
            and left["protected"] == right["protected"] and left["columns"].keys() == right["columns"].keys()
            and left["by_type"].keys() == right["by_type"].keys()
            and {k for k,v in left["by_type"].items() if right["by_type"][k] != v} == {"Workspace"}
            and changed == {"name", "creation", "modified"} and baseline["contract"] == after["contract"]
            and baseline["rows"].keys() == after["rows"].keys()
            and {k for k,v in baseline["rows"].items() if after["rows"][k] != v} == {"Has Role"})


def compare(expected, actual, phase):
    changed = [key for key, value in expected["rows"].items() if actual["rows"].get(key) != value]
    require(not changed, "Changed groups: " + ", ".join(changed))
    require(expected == actual, "Hook or permission drift")
    emit(phase, matched=len(actual["rows"]), roles=True, hooks=True, gateway=False)


def verify_fixture_changes(before, after):
    require(before["contract"] == after["contract"] and before["rows"].keys() == after["rows"].keys()
            and all(after["rows"][k][0] >= v[0] for k, v in before["rows"].items()), "Fixture data lost")
    # Only the contacts and the two deals are touched by these fixture jobs.
    for key in before["rows"].keys() - {"Contact", "CRM Deal"}:
        require(after["rows"][key] == before["rows"][key], "Changed fixture group: " + key)


def stage_replay(seed, record, lock, baseline):
    """Finish the five known install/fixture jobs only, before taking a new baseline."""
    ids = check_storage(seed, record)

    def redis(*args):
        return seed.call("exec", ids["redis-queue"], "redis-cli", "--raw", *args, timeout=30)

    expected = {"default": ["frappe.core.doctype.user.user.create_contact"] * 2 +
                           ["crm.utils.update_modified_background"] * 2,
                "long": ["frappe.search.sqlite_search.build_index"]}
    jobs = []
    for queue, methods in expected.items():
        key = "rq:queue:home-frappe-frappe-bench:" + queue
        batch = redis("LRANGE", key, "0", str(len(methods))).splitlines()
        require(len(batch) == len(methods), "Unexpected fixture queue length")
        actual = []
        for job in batch:
            ref = "rq:job:" + job
            description = redis("HGET", ref, "description")
            method = (re.search(r"\bmethod='([\w.]+)'", description)
                      or re.search(r"\bjob_name='([\w.]+)'", description)
                      or re.match(r"([\w.]+)\(", description))
            require(method and redis("HGET", ref, "status") == "queued", "Unexpected fixture job")
            actual.append(method[1])
            jobs.append(ref)
        require(sorted(actual) == sorted(methods), "Unexpected fixture jobs")
    require(len(set(jobs)) == 5, "Duplicate fixture job")
    emit("fixture_jobs", default=4, long=1)
    seed.compose(record, lock, "run", "--rm", "-T", "--no-deps", "worker",
                 "bench", "worker", "--queue", "default,long", "--burst", timeout=600)
    require(check_storage(seed, record) == ids, "Changed storage after fixture jobs")
    recovery["pending_probe"](seed, ids["redis-queue"])
    require(all(redis("HGET", ref, "status") == "finished" for ref in jobs), "Unconfirmed job result")
    after = inventory(seed, record, lock, False)
    verify_fixture_changes(baseline, after)
    recovery["pending_probe"](seed, ids["redis-queue"])
    marker = local.read_json(seed.directory / MARKER)
    local.save_new(seed.directory / REPLAY, dict(marker, purpose="RES-02"))
    emit("fixture_ready", completed=len(jobs), queue_idle=True,
         changed=[k for k, v in baseline["rows"].items() if v != after["rows"][k]])


def replay_copy(seed, record, lock, project, baseline, files, db):
    """RES-02 storage rehearsal. No source writers, published ports or live backup claims."""
    archive = recovery["b01_archive"]
    idle, stopped = recovery["pending_probe"], recovery["require_stopped"]
    source = check_storage(seed, record)
    queue = source["redis-queue"]
    idle(seed, queue)
    sentinel = "res02-" + secrets.token_hex(12)
    require(seed.call("exec", queue, "redis-cli", "--raw", "SET", sentinel, "planned", "NX", "EX", "7200")
            == "OK", "Redis marker not saved")
    snapshot = int(time.time())
    rdb = recovery["queue_snapshot"](seed, queue, check=True)
    idle(seed, queue)

    def position():
        return sql(seed, source["db"], "SHOW MASTER STATUS;").split()[:2]

    before = position()
    data = recovery["database_dump"](seed, source["db"], db)
    suffix, offset, _ = archive.checkpoint(data)
    require(before == [b"b01-bin." + suffix, offset] == position(), "Changed during snapshot")
    emit("full_snapshot")
    marker, cutoff, cut, replay, point = recovery["marker_interval"](seed, source["db"], db, data)
    parts = dict(files=files, rdb=rdb, dump=gzip.compress(data), binlog=gzip.compress(replay))
    path = local.checked(seed.directory / ("restore-" + secrets.token_hex(5)))
    path.mkdir(mode=0o700)
    archive.verify_parts(path, parts, owner=record["token"])
    archive.write_parts(path, lock, parts, snapshot, cutoff)
    idle(seed, queue)
    require(source == check_storage(seed, record), "Changed source")
    outage = time.monotonic()
    local.stop(seed, record)
    starts = stopped(seed, record, source)
    interval = round(time.monotonic() - cut, 3)
    emit("fenced", interval_s=interval)
    restored, start, end = archive.read_parts(path, lock, owner=record["token"])
    require((start, end) == (snapshot, cutoff) and restored == parts, "Recovery archive mismatch")
    emit("read_back", snapshot=snapshot, cutoff=cutoff, segments=2, transactions=3, point=point,
         sha256={k: hashlib.sha256(v).hexdigest() for k, v in restored.items()})
    stopped(seed, record, source, starts)
    with disposable(lock, "replay", {project, record["project"]}) as (target, dst, ids):
        stopped(seed, record, source, starts)
        recovery["restore_storage"](target, dst, lock, ids, restored, db, marker)
        require(check_storage(target, dst) == ids, "Changed restore target")
        redis = ids["redis-queue"]
        require(target.call("exec", redis, "cat", "/data/dump.rdb", raw=True) == rdb, "RDB mismatch")
        idle(target, redis)
        require(target.call("exec", redis, "redis-cli", "--raw", "GET", sentinel) == "planned",
                "Redis marker not restored")
        emit("replayed", markers=[1, 2], excluded=3, queue_idle=True, redis_loaded=True)
        compare(baseline, inventory(target, dst, lock, True), "after_replay")
        stopped(seed, record, source, starts)
        require(check_storage(target, dst) == ids, "Changed storage after verification")
        idle(target, redis)
        elapsed = round(time.monotonic()-outage, 3)
    stopped(target, dst, ids)
    stopped(seed, record, source, starts)
    emit("storage_verified", elapsed_s=elapsed, site_opened=False)


def candidate_lock(image, original, seed, *, copy=None):
    if image is None:
        return None
    require(bool(seed) != bool(copy) and re.fullmatch("sha256:[a-f0-9]{64}", image) and image != original,
            "Expected --rehearse or --check-copy with a distinct pinned candidate")
    return dict(app_id=image, app_tag=image)


def rehearse(name, lock, project, *, replay=False, stage=False, candidate=None):
    require(candidate is None or not (replay or stage), "No candidate in recovery mode")
    seed, record = seed_project(name, lock, project)
    target_lock = candidate or lock
    if candidate:
        require(seed.image(candidate["app_id"])["Id"] == candidate["app_id"], "Missing candidate")
        emit("candidate", image=candidate["app_id"])
    status = local.checked(seed.directory / REPLAY)
    if replay:
        require(local.read_json(status) == dict(local.read_json(seed.directory / MARKER), purpose="RES-02"),
                "Expected a prepared RES-02 seed")
    else:
        require(not status.exists(), "Use a fresh seed for this operation")
    try:
        local.db_start(seed, record, lock)
        database = check_storage(seed, record)["db"]
        baseline = inventory(seed, record, lock, False)
        emit("baseline", counts={key: row[0] for key, row in baseline["rows"].items()},
             contract=baseline["contract"])
        if stage:
            stage_replay(seed, record, lock, baseline)
            return
        files = op(seed, record, lock, recovery["SNAPSHOT"])
        with tarfile.open(fileobj=io.BytesIO(files)) as archive:
            cfg = json.load(archive.extractfile(recovery["CONFIG"]))
        db = cfg["db_name"]
        require(db == "saures_test_" + record["token"][:12] and (cfg.get("db_user") or db) == db
                and re.fullmatch("[a-zA-Z0-9]+", cfg["db_password"]), "Wrong disposable database")
        if replay:
            replay_copy(seed, record, lock, project, baseline, files, db)
            return
        dump = sql(seed, database, b"", 'mariadb-dump --defaults-extra-file="$cnf" '
                   '--single-transaction --quick --skip-lock-tables --hex-blob --databases '+db)
        require(0 < len(dump) <= local.MAX_PAYLOAD, "Empty or oversized seed")
        emit("snapshot", bytes=len(dump), sha256=hashlib.sha256(dump).hexdigest())
        with disposable(target_lock, "copy", {project, record["project"]}) as (target, dst, ids):
            sql(target, ids["db"], dump)
            op(target, dst, target_lock, recovery["RESTORE"], files)
            require(check_storage(target, dst) == ids, "Restored storage changed")
            emit("restored")
            sql(target, ids["db"], f"CREATE USER '{db}'@'%' IDENTIFIED BY '{cfg['db_password']}';"
                                   f"GRANT ALL ON `{db}`.* TO '{db}'@'%';")
            del cfg, files, dump
            expected = baseline
            if candidate:
                derived = {"decoded_audio", "qa_cards", "qa_events"}
                expected = dict(baseline, rows={k: v for k, v in baseline["rows"].items() if k not in derived})
            compare(expected, inventory(target, dst, target_lock, True,
                                        migrated=False if candidate else None), "copied")
            diagnostic = None
            for number in (1, 2):
                require(check_storage(target, dst) == ids, "Copy changed")
                script = (HERE / "e1-migration-site.py").read_text() + "\nmigrate_copy()\n"
                started = time.monotonic()
                result = probe(target, dst, target_lock, script, "migration", timeout=600)
                emit("migration", number=number, elapsed_s=round(time.monotonic()-started, 2), **result)
                require(result["completed"] is True, "Migration did not complete")
                after = inventory(target, dst, target_lock, True, migrated=True if candidate else None)
                if candidate and baseline["rows"]["Has Role"] != after["rows"]["Has Role"]:
                    left = role_digest(seed, record, lock)
                    right = role_digest(target, dst, target_lock)
                    emit("role_diff", before=left["count"], after=right["count"],
                         assignments_match=left["assignments"] == right["assignments"],
                         contract_match=baseline["contract"] == after["contract"],
                         changed_types=sorted(k for k,v in left["by_type"].items() if right["by_type"].get(k) != v),
                         changed=sorted(k for k,v in left["columns"].items() if right["columns"].get(k) != v))
                    if number == 1 and workspace_only(left, right, baseline, after):
                        diagnostic = after
                        emit("diagnostic_only", number=1, utc_verified=True)
                        continue
                if diagnostic is not None:
                    compare(diagnostic, after, "diagnostic_second_pass")
                compare(baseline, after, "after_" + str(number))
                if candidate:
                    emit("utc_verified", number=number, legacy_calls=after["rows"]["CRM Call Log"][0])
            require(check_storage(target, dst) == ids, "Copy changed after migration")
        compare(baseline, inventory(seed, record, lock, False), "fallback_seed")
    finally:
        local.stop(seed, record)
        local.stopped(seed, record)
        emit("stopped", project=record["project"])


def queue_stamp(target, redis):
    """Compare only counts and hashes of queued job IDs. Workers are absent on fixture copies."""
    script = """
if redis.call('DBSIZE') > 2048 then return redis.error_reply('unexpected fixture size') end
local keys = redis.call('KEYS', 'rq:queue:*')
table.sort(keys)
local result = {}
for _,k in ipairs(keys) do
    local n = redis.call('LLEN', k)
    if n > 256 then return redis.error_reply('unexpected queue size') end
    table.insert(result, redis.sha1hex(k..':'..table.concat(redis.call('LRANGE', k, 0, -1),'|')))
end
return redis.sha1hex(table.concat(result, ','))
"""
    stamp = target.call("exec", redis, "redis-cli", "--raw", "EVAL_RO", script, "0", timeout=10)
    require(re.fullmatch(r"[a-f0-9]{40}", stamp), "Unconfirmed queue")
    return stamp


def exercise_fixture(lock, project, *, copy=None, outbox=None, candidate=None):
    """Reuse an offline project. The check never creates, migrates or adopts a live site."""
    require(candidate is None or (copy and not outbox), "Candidate requires an isolated copy")
    if copy:
        lock = candidate or lock
        name, expected = copy
        require(re.fullmatch("e033-copy-[a-f0-9]{16}", name)
                and re.fullmatch("saures-frappe-[0-9a-f]{12}", expected)
                and expected != project, "Expected a distinct migration copy")
        target = b01.Docker(local.checked(local.STATE / name))
        record = local.read_json(target.directory / "owner.json")
        require(record["project"] == expected and record["kind"] == "b01"
                and record["image_id"] == lock["app_id"] and record["stage"] == "provisioning",
                "Unexpected migration copy")
        ids = check_storage(target, record)
    else:
        target, record = seed_project(outbox, lock, project)
        marker = local.read_json(target.directory / MARKER)
        require(local.read_json(target.directory / REPLAY) == dict(marker, purpose="RES-02"),
                "Expected a prepared RES-02 seed")
        ids = marker["storage"]
    recovery["require_stopped"](target, record, ids)
    try:
        local.db_start(target, record, lock)
        require(check_storage(target, record) == ids, "Changed storage")
        if copy:
            if candidate:
                before = inventory(target, record, lock, True, migrated=True)
            stamp = queue_stamp(target, ids["redis-queue"])
            script = "\n".join((HERE / f).read_text() for f in
                               ("e1-migration-site.py", "e1-b01-read-latency.py", "e1-b01-workflow.py"))
            for entry in ("read_latency", "workflow"):
                outcome = probe(target, record, lock, script + f"\n{entry}()\n", entry, timeout=600)
                require(queue_stamp(target, ids["redis-queue"]) == stamp, "Queue changed during fixture check")
                emit(entry, queue_order_unchanged=True, **outcome)
                require(outcome.get("completed" if entry == "read_latency" else "rolled_back") is True
                        and check_storage(target, record) == ids, "Incomplete fixture exercise")
            if candidate:
                compare(before, inventory(target, record, lock, True, migrated=True), "after_rollback")
        else:
            recovery["pending_probe"](target, ids["redis-queue"])
            script = 'import sys\nsys.argv=["e1-outbox","--drill"]\n' + (HERE / "e1-outbox.py").read_text()
            result = probe(target, record, lock, script, "outbox", timeout=485)
            recovery["pending_probe"](target, ids["redis-queue"])
            require(result["elapsed_s"] >= 305 and result["after_rollback_s"] == 0
                    and result["delayed_s"] > 300 and result["transport_enabled"] is False
                    and check_storage(target, record) == ids, "Incomplete outbox drill")
            emit("outbox", **result)
    finally:
        local.stop(target, record)
        recovery["require_stopped"](target, record, ids)
        emit("stopped", project=record["project"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--candidate-image", help="Pinned local UTC build for --rehearse or --check-copy only")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--prepare", action="store_true")
    action.add_argument("--rehearse", metavar="SEED")
    action.add_argument("--stage-replay", metavar="SEED")
    action.add_argument("--replay", metavar="SEED")
    action.add_argument("--check-copy", nargs=2, metavar=("COPY", "COPY_PROJECT"))
    action.add_argument("--outbox", metavar="RES_SEED")
    args = parser.parse_args()
    require(__debug__ and re.fullmatch("sha256:[a-f0-9]{64}", args.image)
            and re.fullmatch("saures-frappe-[0-9a-f]{12}", args.project), "Expected pinned B01")
    candidate = candidate_lock(args.candidate_image, args.image, args.rehearse, copy=args.check_copy)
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
            if args.check_copy or args.outbox:
                exercise_fixture(lock, args.project, copy=args.check_copy, outbox=args.outbox, candidate=candidate)
            elif args.prepare:
                prepare(lock, args.project)
            elif args.stage_replay:
                rehearse(args.stage_replay, lock, args.project, stage=True)
            elif args.replay:
                rehearse(args.replay, lock, args.project, replay=True)
            else:
                rehearse(args.rehearse, lock, args.project, candidate=candidate)
        finally:
            with local.operation_lock():
                require(active_site(args.image, args.project) == live, "B01 changed during rehearsal")
            emit("checked_live", live_unchanged=True)
        emit("finished")


if __name__ == "__main__":
    main()
