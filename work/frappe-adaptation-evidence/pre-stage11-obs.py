"""B01-only TLS, liveness, latency and internal service probes. No user traffic capture."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import base64
import http.client
import json
import math
import os
from pathlib import Path
import re
import runpy
import socket
import ssl
import sys
import time

sys.path[:0] = [str(Path("infra").resolve()), str(Path("gates").resolve())]
import b01
import b01_archive
import local
import monitoring


def require(test, message):
    if not test:
        raise ValueError(message)


def test_tls(directory):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_verify_locations(cafile=str(directory/"server.crt"))
    for name, trust in ((b01.SITE, ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)), ("wrong.invalid", ctx)):
        with socket.create_connection(("127.0.0.1", b01.PORT), timeout=30) as sock:
            try:
                trust.wrap_socket(sock,server_hostname=name)
            except ssl.SSLCertVerificationError:
                continue
            raise ValueError("TLS negative check failed")
    with socket.create_connection(("127.0.0.1", b01.PORT), timeout=30) as sock:
        with ctx.wrap_socket(sock,server_hostname=b01.SITE) as tls:
            expires = int(ssl.cert_time_to_seconds(tls.getpeercert()["notAfter"]))
            version = tls.version()
    plain = http.client.HTTPConnection("127.0.0.1", b01.PORT, timeout=30)
    plain.request("GET", "/api/method/ping")
    response = plain.getresponse()
    require(response.status == 400, "Unexpected plaintext response")
    plain.close()
    conn = http.client.HTTPSConnection("127.0.0.1", b01.PORT, context=ctx, timeout=30)
    conn.request("GET", "/socket.io/?EIO=4&transport=websocket", headers={
        "Connection":"Upgrade","Upgrade":"websocket","Origin":"https://127.0.0.1:18811",
        "Sec-WebSocket-Version":"13","Sec-WebSocket-Key":base64.b64encode(os.urandom(16)).decode()})
    require(conn.getresponse().status == 101, "WebSocket upgrade")
    conn.close()
    print(json.dumps(dict(tls=version, expires=expires, wrong_name="rejected", untrusted="rejected",
                          plaintext=400, websocket=101)), flush=True)
    return ctx, expires


def valid_pong(response, data):
    if len(data) > 1024:
        return False
    # A bounded HTTPResponse.read can return a valid JSON prefix on premature EOF.
    if response.length:
        raise http.client.IncompleteRead(data, response.length)
    try:
        # Preserve duplicate keys, including equivalent Unicode escapes.
        return json.loads(data, object_pairs_hook=tuple) == (("message", "pong"),)
    except (ValueError, RecursionError):
        return False


def ping(ctx):
    conn = http.client.HTTPSConnection("127.0.0.1", b01.PORT, context=ctx, timeout=30)
    try:
        start = time.monotonic()
        conn.request("GET", "/api/method/ping")
        response = conn.getresponse()
        data = response.read(1025)
        elapsed = round(1000*(time.monotonic()-start))
        status = response.status
        if 500 <= status < 600 or (status == 200 and valid_pong(response, data)):
            return status, elapsed
        return None, elapsed  # Received HTTP, but the ping contract failed.
    finally:
        conn.close()


def health(engine,ids):
    db = engine.call("exec",ids["db"],"mariadb","--defaults-extra-file=/var/lib/mysql/.my-healthcheck.cnf",
                     "-NB","-e","SELECT @@version,@@log_bin,@@sync_binlog,@@read_only")
    queue = engine.call("exec",ids["redis-queue"],"redis-cli","ping")
    cache = engine.call("exec",ids["redis-cache"],"redis-cli","ping")
    worker_log = engine.call("logs", "--since", "5m", "--tail", "600", ids["worker"], raw=True)
    worker = worker_log.count(b"Job OK")
    scheduled = sum(b"scheduled_job" in line and b"Job OK" in line for line in worker_log.splitlines())
    # Logs can predate a stop. Require both live containers as well as recent completions.
    def running(name):
        try:
            state = engine.inspect("container", ids[name])["State"]
        except (IndexError, KeyError, TypeError):
            raise ValueError("Missing service state") from None
        require(isinstance(state, dict) and all(type(state.get(flag)) is bool
                for flag in ("Running", "Paused", "Restarting")), "Invalid service state")
        return state["Running"] and not state["Paused"] and not state["Restarting"]

    worker_up, scheduler_up = running("worker"), running("scheduler")
    age = int(engine.call("exec", "-i", "-w", "/home/frappe/frappe-bench", ids["backend"],
                          "env/bin/python", "-B", "-", payload=Path(__file__).with_name("e1-outbox.py").read_bytes(),
                          timeout=45))
    # Never echo unexpected command output (including Redis authentication errors).
    ready = db_ready(db)
    print(json.dumps(dict(mysql=db if ready else "INVALID",
                          queue="PONG" if queue == "PONG" else "INVALID",
                          cache="PONG" if cache == "PONG" else "INVALID", worker_jobs_ok=worker,
                          scheduled_log_entries=scheduled, worker_running=worker_up,
                          scheduler_running=scheduler_up)), flush=True)
    return ready, queue, cache, worker_up and worker, scheduler_up and scheduled, age, int(time.time())


def db_ready(status):
    fields = status.strip().split("\t")
    return (len(fields) == 4 and re.fullmatch(r"11\.8\.10-MariaDB-ubu[0-9]{4}-log", fields[0]) is not None
            and fields[1:] == ["1", "1", "0"])


def stats_snapshot(raw, project):
    # The CLI can return exit 0 with missing rows. Accept only this B01's
    # single instance of each service and Docker's CPU / binary memory format.
    expected = {f"{project}-{service}-1" for service in (*b01.SERVICES, *b01.STORAGE)}
    memory = r"[0-9]{1,4}(?:\.[0-9]{1,4})?(?:[KMGTPE]i)?B"
    rows = raw.splitlines()
    require(len(rows) == len(expected), "Incomplete Docker statistics")
    for row in rows:
        name, _, usage = row.partition(" ")
        require(name in expected and re.fullmatch(r"[0-9]{1,6}\.[0-9]{2}% " + memory + " / " + memory, usage),
                "Invalid Docker statistics")
        expected.remove(name)
    return rows


def archive_deadlines(directory, record):
    # Pin the owner observed at startup, even if the same image is reused.
    owner = record.get("token")
    require(isinstance(owner, str) and re.fullmatch("[0-9a-f]{64}", owner), "Invalid B01 owner")
    return b01_archive.deadlines(directory, record["image_id"], owner=owner)


def measure(engine, record, minutes, *, partial=None):
    try:
        ids = b01.verify_inventory(engine.ownership(record), record)
    except (LookupError, AttributeError, TypeError):
        # Docker inspect may exit successfully with empty or malformed JSON.
        raise ValueError("Invalid service inventory") from None
    ctx, expires = test_tls(engine.directory)
    status, warmup = ping(ctx)
    print(json.dumps(dict(project=record["project"], image=record["image_id"], ping_status=status, warmup_ms=warmup)),
          flush=True)
    require(status == 200, "No HTTPS ping")
    if not minutes:
        return
    first = int(time.time()//60)*60 + 60
    samples = []
    totals = []
    errors = 0
    invalid = 0
    for end in range(first+60, first+minutes*60+1, 60):
        sleep = end-60-time.time()
        if sleep>0:
            time.sleep(sleep)
        if end == first+minutes*60:
            services = ThreadPoolExecutor(max_workers=1).submit(health,engine,ids)
        values = []
        last_status = None
        while time.time() < end:
            try:
                last_status, latency = ping(ctx)
                if last_status is None:
                    invalid += 1
                values.append((last_status, latency))
            except (OSError, http.client.HTTPException):
                last_status = None
                errors += 1
            time.sleep(min(5,max(0,end-time.time())))
        times = sorted(t for _,t in values)
        totals.extend(times)
        p95 = times[math.ceil(0.95*len(times))-1] if times else 0
        sample = monitoring.Minute(end,len(times),sum(code is not None and code>=500 for code,_ in values),p95)
        print(json.dumps(vars(sample)), flush=True)
        samples.append(sample)
    # Preserve measured aggregates before awaiting independent service probes.
    report = dict(transport_errors=errors, invalid_replies=invalid, operator_notified=False)
    totals.sort()
    if totals:
        report["latency_ms"] = {"p"+str(p):totals[math.ceil(p/100*len(totals))-1] for p in (50,95,99)}
    if partial is not None:
        partial.update(report, minutes=[vars(sample) for sample in samples])
    db, queue, cache, worker, scheduled, age, checked = services.result()
    observed = int(time.time())
    require(0 <= observed-checked <= 120,"Stale service probes")
    backup_due, binlog_due = archive_deadlines(engine.directory, record)
    result = monitoring.evaluate(now=observed, live=last_status == 200, db=bool(db),
            queue=queue=="PONG" and cache=="PONG",optional=bool(worker and scheduled),
            outbox_seconds=age,backup_due=backup_due,binlog_due=binlog_due, tls_expires=expires,
            operation="read",minutes=samples)
    # No archived binlog or backup before the first restoration exercise.
    report.update(assessment=result, messenger_outbox_age_s=age, health_epoch=checked, window_epoch=observed,
                  scope="ping, one worker, messenger outbox; no offsite evidence")
    if partial is not None:
        partial.update(report)
    raw = engine.call("stats","--no-stream","--format","{{.Name}} {{.CPUPerc}} {{.MemUsage}}", *ids.values())
    report["docker_stats_snapshot"] = stats_snapshot(raw, record["project"])
    path = engine.directory / ("obs-"+str(observed)+".json")
    local.save_new(path,report)
    require(local.read_json(path)==report,"Local receiver failed")
    print(json.dumps(report))


def publish(path, report):
    # Persist first even when stdout is already closed. Keep receiver errors
    # out of the original exception context, which may contain command output.
    try:
        local.save_new(path, report)
        require(local.read_json(path) == report, "Local receiver failed")
    except (OSError, local.Blocked, ValueError):
        report["receiver_failed"] = True
    try:
        print(json.dumps(report), flush=True)
    except (OSError, ValueError):
        return False
    return not report.get("receiver_failed")


def freshness(directory, record):
    """Measure authenticated local archive deadlines only, independent of HTTP and Docker."""
    if not __debug__:
        raise SystemExit("Assertions required for the QA receiver")
    require(re.fullmatch(r"saures-frappe-[0-9a-f]{12}", record["project"]), "Wrong B01 project")
    report = dict(scope="local archive deadlines only", image=record["image_id"],
                  project=record["project"], operator_notified=False, alerts=[])
    try:
        backup, binlog = archive_deadlines(directory, record)
        now = int(time.time())
        require(all(type(t) is int and 0 <= t <= now + b01_archive.FRESH_SECONDS for t in (backup, binlog)),
                "Invalid archive deadlines")
        report.update(now=now, backup_due=backup, binlog_due=binlog)
        for name, due in (("backup", backup), ("binlog", binlog)):
            # Zero means no authenticated current deadline. Its age is unknown.
            report[name + "_remaining_s"] = due - now if due else None
            if due <= now:
                report["alerts"].append(name.upper() + "_MISSING")
    except (OSError, local.Blocked, TypeError, ValueError) as error:
        report.update(now=int(time.time()), failure=type(error).__name__, alerts=["PROBE_FAILED"])
    try:
        deliver = runpy.run_path(str(Path(__file__).with_name("e1-obs-check.py")))["deliver"]
        receipt = deliver({"freshness": report})
        require(receipt["acknowledged"] == 1 and receipt["received"] == {"freshness": report["alerts"]}
                and receipt["operator_notified"] is False, "Unconfirmed QA receipt")
        report["qa"] = receipt
    except (OSError, AssertionError, KeyError, TypeError, ValueError):
        report["qa_failed"] = True
    path = directory / f"obs-freshness-{time.time_ns()}.json"
    if not publish(path, report) or report["alerts"] or report.get("qa_failed"):
        raise SystemExit(1)


def observe(directory, record, minutes):
    # A failed preflight or a lost service probe must not leave the last READY
    # window as the only local signal. Never log response bodies or CLI output.
    partial = {}
    try:
        measure(b01.Docker(directory), record, minutes, partial=partial)
        return
    except (OSError, http.client.HTTPException, local.Blocked, ValueError) as error:
        alerts = partial.get("assessment", {}).get("alerts", [])
        failure = {
            **partial,
            "project": record["project"], "image": record["image_id"],
            "observed": int(time.time()), "operator_notified": False,
            "failure": type(error).__name__, "complete_window": False,
            "assessment": {"readiness": "NOT_READY", "alerts": ["PROBE_FAILED", *alerts]},
        }
    publish(directory / f"obs-failed-{time.time_ns()}.json", failure)
    raise SystemExit(1) from None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--minutes", choices=(0,5), type=int, default=5)
    mode.add_argument("--freshness", action="store_true",
                      help="Check local backup and binlog deadlines now and require a private QA receipt")
    args = parser.parse_args()
    require(re.fullmatch("sha256:[0-9a-f]{64}", args.image), "Exact image required")
    directory = local.checked(local.STATE/("b01-"+args.image[7:19]))
    r = local.read_json(directory/"owner.json")
    require(r["kind"]=="b01" and r["stage"]=="ready" and r["image_id"]==args.image,"Wrong B01")
    if args.freshness:
        freshness(directory, r)
    else:
        observe(directory,r,args.minutes)
