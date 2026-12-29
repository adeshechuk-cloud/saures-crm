"""Planned interruptions on the newly provisioned local B01, before user fixtures."""
import json
import os
from pathlib import Path
import re
import secrets
import sys
import time

sys.path[:0] = [str(Path("infra").resolve()), str(Path("gates").resolve())]
import b01
import local
import monitoring


def require(value, reason):
    if not value:
        raise ValueError(reason)


def exercise(engine, record):
    ids = b01.verify_inventory(engine.ownership(record), record)
    require(record["kind"] == "b01" and record["stage"] == "ready" and record.get("restricted"), "Wrong profile")
    # Confirm the synthetic guards on the actual live site before interrupting services.
    engine.compose(record, {"app_id": record["image_id"]}, "run", "--rm", "-T", "--no-deps", "--entrypoint",
                   "/home/frappe/frappe-bench/env/bin/python", "ops", "-", payload=b01.CHECK.encode(), timeout=180)
    endpoint = "https://127.0.0.1:18811/api/method/ping"

    def ping():
        try:
            result = local.run(["/usr/bin/curl", "-q", "--noproxy", "*", "--fail", "--silent",
                                "--max-time", "10", "--cacert", str(engine.directory/"server.crt"), endpoint])
            return json.loads(result) == {"message": "pong"}
        except (local.Blocked, ValueError):
            return False

    def sql_ok():
        try:
            flags = engine.call("exec", ids["db"], "mariadb",
                                "--defaults-extra-file=/var/lib/mysql/.my-healthcheck.cnf", "-NB", "-e",
                                "SELECT @@log_bin, @@sync_binlog, @@read_only", timeout=12)
            return flags == "1\t1\t0"
        except local.Blocked:
            return False

    def redis_ok(service):
        try:
            return engine.call("exec", ids[service], "redis-cli", "ping", timeout=12) == "PONG"
        except local.Blocked:
            return False

    def running(service):
        state = engine.inspect("container", ids[service])["State"]
        return state["Running"] and not state["Paused"] and not state["Restarting"]

    report = []
    path = engine.directory / ("service-drill-" + str(time.time_ns()))
    path.mkdir(mode=0o700)

    def observe(label, expected):
        background = {name: running(name) for name in ("worker", "scheduler")}
        db = sql_ok()
        queue = redis_ok("redis-queue") and redis_ok("redis-cache")
        result = monitoring.service_health(live=ping(), db=db, queue=queue, optional=all(background.values()))
        sample = dict(step=label, epoch=int(time.time()), db=db, queue=queue, **background, **result)
        file = path / (label + ".json")
        local.save_new(file, sample)
        require(local.read_json(file) == sample, "Local receiver failed")
        report.append(sample)
        require(set(expected) <= set(result["alerts"]), "Missing alert: " + label)
        if not expected:
            require(result["readiness"] == "READY", "Not recovered")

    def wait_for(probe, message):
        for _ in range(30):
            if probe():
                return
            time.sleep(2)
        raise ValueError(message)

    stopped = []
    probe_id = "b01-" + secrets.token_hex(10)
    def job_state():
        key = "rq:job:" + b01.SITE + "||" + probe_id
        return engine.call("exec", ids["redis-queue"], "redis-cli", "--raw", "HGET", key, "status", timeout=15)

    def stop(name):
        stopped.append(name)
        engine.call("stop", "-t", "180", ids[name], timeout=240)
        require(not running(name), "Service did not stop")
        if name in ("db", "redis-queue"):
            require(engine.inspect("container", ids[name])["State"]["ExitCode"] == 0, "Unclean stop")

    def start(name):
        engine.call("start", ids[name])
        require(running(name), "Service did not start")
        stopped.remove(name)

    wait_for(ping, "HTTPS not ready")
    observe("before", [])
    try:
        stop("worker")
        require(running("scheduler"), "Unexpected combined interruption")
        observe("worker-only", ["BACKGROUND"])
        start("worker")
        stop("scheduler")
        observe("scheduler", ["BACKGROUND"])
        stop("worker")
        observe("worker", ["BACKGROUND"])
        require(not engine.call("exec", ids["redis-queue"], "redis-cli", "--scan", "--pattern", "rq:queue:*"),
                "Queue not drained")
        # Shut down cleanly, retaining all volumes. Never run a second writer.
        stop("db")
        observe("database", ["DATABASE", "BACKGROUND"])
        start("db")
        wait_for(sql_ok, "DB not recovered")
        stop("redis-queue")
        observe("queue", ["QUEUE", "BACKGROUND"])
        start("redis-queue")
        wait_for(lambda: redis_ok("redis-queue"), "Redis not recovered")
        # A real, read-only RQ job must wait while the only worker is stopped.
        script = f"""
import sys
sys.path.insert(0, "/opt/saures")
import ops
frappe = ops.connect()
try:
    assert frappe.conf.saures_b01 and frappe.local.site == "saures-test.localhost"
    frappe.enqueue("frappe.ping", queue="short", job_id={probe_id!r})
finally:
    frappe.destroy()
"""
        engine.call("exec", "-i", "-w", "/home/frappe/frappe-bench", ids["backend"],
                    "env/bin/python", "-B", "-", payload=script.encode(), timeout=180)
        require(job_state() == "queued", "Probe job missing")
        since = time.monotonic()
        time.sleep(5)
        require(job_state() == "queued" and not running("worker"), "Unexpected job consumer")
        pending_seconds = round(time.monotonic() - since, 3)
        start("worker")
        wait_for(lambda: job_state() == "finished", "Worker failed to drain probe")
    finally:
        failed = []
        for name in reversed(stopped.copy()):
            try:
                if not running(name):
                    start(name)
            except (local.Blocked, ValueError):
                failed.append(name)
        require(not failed, "Failed to recover " + ", ".join(failed))
    wait_for(ping, "HTTPS not recovered")
    require(b01.verify_inventory(engine.ownership(record), record) == ids, "Inventory changed")
    observe("after", [])
    print(json.dumps(dict(project=record["project"], image=record["image_id"], probes=report,
                          rq=dict(method="frappe.ping", queued_seconds_min=pending_seconds, finished=True),
                          delivery="local file read back", operator_notified=False), indent=2))


if __name__ == "__main__":
    image, project = sys.argv[1:]
    require(re.fullmatch("sha256:[0-9a-f]{64}", image), "Exact image required")
    os.umask(0o077)
    with local.operation_lock():
        engine = b01.Docker(local.STATE/("b01-"+image[7:19]))
        record = local.read_json(engine.directory/"owner.json")
        require(record["project"] == project and record["image_id"] == image, "Foreign project")
        exercise(engine, record)
