"""Recover a verified B01 backup + binlog in a fresh internal network.

Run from the isolated B01 SAURES-CRM-frappe folder. Never promotes a clone,
starts consumers or publishes ports. The original remains online throughout.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import time

HERE = Path(__file__).resolve().parent
lab = runpy.run_path(str(HERE / "e1-migration.py"))
r, b01, local, require, emit = (lab[k] for k in ("recovery", "b01", "local", "require", "emit"))
archive, sql = r["b01_archive"], r["sql"]

ISOLATE = r"""
import json
site = ops.site_config()
common = json.loads((ops.SITES/"common_site_config.json").read_text())
for key, expected in (("redis_cache", "redis://redis-cache:6379"),
                      ("redis_queue", "redis://redis-queue:6379"),
                      ("redis_socketio", "redis://redis-queue:6379"), ("db_host", "db")):
    if common.get(key) != expected or site.get(key, expected) != expected:
        raise ValueError("Non-local service")
if "mcp_gateway_url" in site or "mcp_gateway_url" in common or site.get("saures_b01") != 1:
    raise ValueError("Wrong B01")
site.update(ops.SAFETY, saures_telephony_network=0, host_name="http://saures-test.localhost:8000")
ops.write_json(ops.SITE_DIR/"site_config.json",site)
ops.verify_marker()
"""

CHECK = """
import sys
sys.path.insert(0, "/opt/saures")
import ops
ops.verify_marker()
frappe = ops.connect()
try:
    ops.require_no_gateway(frappe)
    from frappe.utils.scheduler import is_scheduler_inactive
    if (not is_scheduler_inactive(False) or frappe.conf.saures_telephony_network != 0
            or frappe.db.exists("Email Account", {"enable_incoming": 1})
            or frappe.db.exists("Email Account", {"enable_outgoing": 1})):
        raise ValueError("Automation enabled on recovery target")
    print('{"closed":true}')
finally:
    frappe.db.rollback()
    frappe.destroy()
"""

PING = """
import http.client
import json
import time
for attempt in range(%d):
    status = None
    connection = http.client.HTTPConnection("backend", 8000, timeout=5)
    try:
        connection.request("GET", "/api/method/ping",
                           headers={"Host":"saures-test.localhost","X-Frappe-Site-Name":"saures-test.localhost"})
        response = connection.getresponse()
        status = response.status
        data = response.read(1025)
        if response.status == 200 and len(data) <= 1024 and json.loads(data,object_pairs_hook=tuple) == (("message","pong"),):
            print(json.dumps({"http":200,"attempts":attempt+1}))
            break
    except (OSError, http.client.HTTPException, ValueError):
        pass
    finally:
        connection.close()
    time.sleep(2)
else:
    print(json.dumps({"http":status if status != 200 else None,"attempts":attempt+1}))
"""


def replay_sql(blob, db):
    """Call only after read_tail has authenticated and verified the whole archive."""
    require(re.fullmatch("saures_test_[a-f0-9]{12}", db), "Wrong database")
    header, _, data = blob.partition(b"\n")
    boundary = re.fullmatch(rb"-- B01 cutoff b01-bin\.\d{6} [1-9]\d* 0-11-([1-9]\d*)", header)
    require(boundary, "Missing journal boundary")
    data = re.sub(rb"\A(?:-- B01 event [^\r\n]*\n)*", b"", data)
    maps = re.findall(rb"(?m)^#[^\n]*CRC32 0x[\da-fA-F]{8}[ \t]+Table_map: ([^\n]+)", data)
    prefix = b"`" + db.encode("ascii") + b"`.`"
    require(maps and all(row.startswith(prefix) for row in maps), "Unexpected replay table")
    return data, int(boundary[1])


def select(directory, owner, lock, snapshot, cutoff, *, proof=None):
    path, parts, start, end = archive.read_snapshot(
        directory, lock["app_id"], snapshot, backup_only=True, owner=owner)
    require(start == end == snapshot, "Wrong recovery snapshot")
    tail = archive.read_tail(path, lock, parts, snapshot, cutoff)
    db = archive.site_config(parts["files"])["db_name"]
    replay, final = replay_sql(archive.unpack(tail), db)
    dump = archive.unpack(parts["dump"])
    base = archive.checkpoint(dump)[2]
    require(final > base, "Empty journal")
    checked = dict(snapshot=snapshot, cutoff=cutoff, transactions=final-base,
                   backup_sha256={k: hashlib.sha256(v).hexdigest() for k, v in parts.items()},
                   journal_sha256=hashlib.sha256(tail).hexdigest())
    if proof is not None:
        proof.update(checked, archive=path.name, final_sequence=final)
    emit("verified_backup", **checked)
    return db, dump, replay, final, parts


def backend_inventory(target, dst, storage):
    resources = target.ownership(dst)
    rows = resources["container"]
    networks = resources["network"]
    require(len(networks) == 1 and networks[0]["Name"] == dst["project"] + "_local"
            and networks[0]["Internal"] is True and b01.verify_storage(resources, dst) == storage
            and all(not row["HostConfig"]["PortBindings"] and
                    set(row["NetworkSettings"]["Networks"]) == {dst["project"] + "_local"} for row in rows),
            "Unexpected recovery network or storage")
    app, = [c for c in rows if c["Config"]["Labels"]["com.docker.compose.service"] == "backend"]
    ids = r["container_ids"](rows)
    require(ids == dict(storage, backend=app["Id"]) and app["Image"] == dst["image_id"]
            and all(c["State"]["Status"] == "running" and c["State"]["Running"]
                    and not c["State"]["Paused"] and not c["State"]["Restarting"]
                    and c["State"]["StartedAt"] for c in rows),
            "Unexpected application inventory")
    b01.verify_restrictions(app)
    return ids, {c["Id"]: c["State"]["StartedAt"] for c in rows}


def exercise_dependencies(target, dst, lock, storage, hosts):
    """Stop one storage service at a time on the disposable recovery target only."""
    health = runpy.run_path(str(HERE.parents[1] / "SAURES-CRM-frappe/gates/monitoring.py"))["service_health"]
    require(dst.get("stage") == "provisioning" and dst["kind"] == "b01"
            and re.fullmatch("e033-recovery-[a-f0-9]{16}", target.directory.name)
            and target.directory == local.checked(local.STATE / target.directory.name)
            and dst["image_id"] == lock["app_id"], "A new isolated recovery target is required")

    def ready(name):
        try:
            if name == "db":
                return target.call("exec", hosts[name], "mariadb",
                                   "--defaults-extra-file=/var/lib/mysql/.my-healthcheck.cnf",
                                   "-NB", "-e", "SELECT 1", timeout=12) == "1"
            return target.call("exec", hosts[name], "redis-cli", "ping", timeout=12) == "PONG"
        except local.Blocked:
            return False

    def observe(step, expected):
        db = ready("db")
        queue = ready("redis-queue") and ready("redis-cache")
        reply = lab["probe"](target, dst, lock, PING % (1 if expected else 24), "http", timeout=210)
        # No worker or scheduler is allowed on the copy, so it remains DEGRADED at best.
        result = health(live=reply["http"] == 200, db=db, queue=queue, optional=False)
        emit("health", step=step, db=db, queue=queue, http=reply["http"], **result)
        require(set(result["alerts"]) - {"LIVENESS", "BACKGROUND"} == set(expected)
                and result["readiness"] == ("NOT_READY" if expected else "DEGRADED"),
                "Unexpected storage alarm")

    observed, starts = backend_inventory(target, dst, storage)
    require(observed == hosts, "Wrong recovery inventory")
    observe("before", [])
    for name, alarm in (("db", "DATABASE"), ("redis-queue", "QUEUE")):
        require(backend_inventory(target, dst, storage) == (hosts, starts), "Recovery services changed")
        r["pending_probe"](target, hosts["redis-queue"])
        require(backend_inventory(target, dst, storage) == (hosts, starts), "Target changed before interruption")
        target.call("stop", "-t", "180", hosts[name], timeout=240)
        state = target.inspect("container", hosts[name])["State"]
        require(state["Status"] == "exited" and state["ExitCode"] == 0, "Unclean shutdown")
        observe(name, [alarm])
        require(r["containers"](target, dst) == hosts, "Stopped service changed")
        target.call("start", hosts[name], timeout=120)
        for _ in range(40):
            if ready(name):
                break
            time.sleep(2)
        observed, current = backend_inventory(target, dst, storage)
        require(ready(name) and observed == hosts
                and {key for key, stamp in starts.items() if stamp != current[key]} == {hosts[name]},
                "Unexpected restart during recovery")
        starts = current
        observe(name + "_restored", [])
        require(backend_inventory(target, dst, storage) == (hosts, starts), "Services changed during probe")
    r["pending_probe"](target, hosts["redis-queue"])


def restore_storage(target, dst, ids, lock, db, dump, replay, final, parts):
    database, queue = ids["db"], ids["redis-queue"]
    # The dump is a baseline, not a series of new application transactions.
    sql(target, database, b"SET SESSION sql_log_bin=0;\n" + dump)
    sql(target, database, replay)
    pos = sql(target, database, "SELECT @@global.gtid_binlog_pos;").strip()
    require(pos == b"0-11-%d" % final, "Final journal position mismatch")
    emit("journal_applied", final_sequence=final)
    r["restore_site_queue"](target, dst, lock, ids, parts, db, script=r["RESTORE"] + ISOLATE)
    require(lab["check_storage"](target, dst) == ids, "Changed storage")
    require(target.call("exec", queue, "cat", "/data/dump.rdb", raw=True) == parts["rdb"],
            "Changed Redis file")
    r["pending_probe"](target, queue)
    require(lab["probe"](target, dst, lock, CHECK, "safety") == {"closed":True}, "Unconfirmed profile")
    return lab["probe"](target, dst, lock, r["INVENTORY"], "inventory")



def restore(lock, project, snapshot, cutoff, *, exercise=False, trial=False, verify_trial=None, detached=None):
    image = lock["app_id"]
    started = time.monotonic()
    with local.operation_lock():
        live = lab["active_site"](image, project)
        source = b01.Docker(local.STATE / ("b01-" + image[7:19]))
        owner = local.read_json(source.directory / "owner.json")
        require(owner["project"] == project and owner["image_id"] == image, "Source drift")
        base = local.checked(source.directory / "idle-trials") if trial else source.directory
        if detached is not None:
            require(trial and not exercise and verify_trial is not None
                    and local.checked(detached).parent == local.STATE
                    and detached.name.startswith(".returned-") and detached.is_dir(),
                    "Expected a temporary returned bundle")
            base = detached
        emit("selected", trial=trial)
        proof = {}
        db, dump, replay, final, parts = select(base, owner["token"], lock, snapshot, cutoff, proof=proof)
        if verify_trial is not None:
            require(trial and not exercise, "Only a passive trial can be verified")
            verify_trial(proof, owner, live)
        live_groups = lab["probe"](source, owner, lock, r["INVENTORY"], "source_inventory")
        before = live_groups
        if detached is not None:
            # Compare a returned generation to its original at the same cutoff.
            # The live site may have accrued new transactions in the meantime.
            original_proof = {}
            original = select(source.directory, owner["token"], lock, snapshot, cutoff, proof=original_proof)
            require(original_proof == proof, "Returned generation differs from original")
        require(lab["active_site"](image, project) == live, "Source changed during inventory")
    try:
        excluded = {project}
        if detached is not None:
            with lab["disposable"](lock, "reference", excluded) as (ref, rec, volumes):
                excluded.add(rec["project"])
                before = restore_storage(ref, rec, volumes, lock, *original)
                require(len(before) == 24 and before.keys() == live_groups.keys(),
                        "Incomplete reference inventory")
            r["require_stopped"](ref, rec, volumes)
        with lab["disposable"](lock, "recovery", excluded) as (target, dst, ids):
            queue = ids["redis-queue"]
            after = restore_storage(target, dst, ids, lock, db, dump, replay, final, parts)
            require(len(before) == 24 and before == after, "Inventory mismatch: " +
                    ", ".join(k for k in before if before[k] != after.get(k)))
            emit("compared", groups=len(after), counts={k:v[0] for k,v in after.items()}, queue_idle=True)
            target.compose(dst, lock, "up", "-d", "--no-deps", "--no-build",
                           "--no-recreate", "--pull", "never", "backend")
            hosts, starts = backend_inventory(target, dst, ids)
            reply = lab["probe"](target, dst, lock, PING % 24, "http", timeout=210)
            require(reply["http"] == 200 and backend_inventory(target, dst, ids) == (hosts, starts), "Application changed")
            r["pending_probe"](target, queue)
            emit("backend_ready", **reply, published=False, seconds=round(time.monotonic()-started, 3))
            if exercise:
                exercise_dependencies(target, dst, lock, ids, hosts)
        r["require_stopped"](target, dst, hosts, previous=starts if verify_trial is not None else None)
    finally:
        with local.operation_lock():
            require(lab["active_site"](image, project) == live, "B01 changed during restore")
            emit("source_inventory_verified", services=len(live))
    emit("finished")
    if verify_trial is not None:
        result = dict(groups=len(after), queue_idle=True, backend_http=reply["http"], copy_stopped=True,
                      final_sequence=final)
        if detached is not None:
            result.update(reference_stopped=True, live_differences=sum(after[k] != live_groups[k] for k in after))
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--snapshot", type=int, required=True)
    parser.add_argument("--cutoff", type=int, required=True)
    parser.add_argument("--exercise-dependencies", action="store_true")
    parser.add_argument("--trial", action="store_true", help="Read only the separate idle-trials folder")
    args = parser.parse_args()
    require(__debug__ and re.fullmatch("sha256:[a-f0-9]{64}", args.image)
            and re.fullmatch("saures-frappe-[0-9a-f]{12}", args.project)
            and 0 < args.snapshot <= args.cutoff <= time.time(), "Expected an exact B01 backup")
    os.umask(0o077)
    restore(dict(app_id=args.image, app_tag=args.image), args.project, args.snapshot, args.cutoff,
            exercise=args.exercise_dependencies, trial=args.trial)
