"""B01-only TLS, liveness, latency and internal service probes. No user traffic capture."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import cache
import base64
import fcntl
from hashlib import sha256
import http.client
import json
import math
import os
from pathlib import Path
import re
import runpy
import socket
import ssl
import stat
import sys
from threading import Lock
import time
from time import monotonic

sys.path[:0] = [str(Path("infra").resolve()), str(Path(__file__).resolve().parents[2] / "SAURES-CRM-frappe/gates"), str(Path(__file__).resolve().parent)]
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


def unique(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "Duplicate key")
    return data


def remaining(deadline):
    seconds = deadline - monotonic()
    if seconds <= 0:
        raise TimeoutError("Probe deadline expired")
    return seconds


def emit_sample(data):
    # HTTP and health can finish together. Keep each JSON line in a single write.
    sys.stdout.write(json.dumps(data) + "\n")
    sys.stdout.flush()


class ProbeProgress:
    """Failure-only snapshot. A reader may still be blocked when the collector times out."""
    names = ("outbox", "db", "redis-queue", "redis-cache", "worker_logs", "worker", "scheduler")

    def __init__(self):
        self.lock = Lock()
        self.calls = {}
        self.enter("engine")

    def enter(self, stage):
        self.stage = stage
        self.start = monotonic()

    def run(self, name, probe, *args, **kwargs):
        # Only a fixed label and monotonic timestamps cross the thread boundary.
        with self.lock:
            start = monotonic()
            self.calls[name] = ("running", start, None)
        status = "failed"
        try:
            result = probe(*args, **kwargs)
            status = "done"
            return result
        finally:
            with self.lock:
                self.calls[name] = (status, start, monotonic())

    def failure(self, partial):
        def ms(seconds):
            return round(1000 * min(120, max(0, seconds)))

        with self.lock:
            now = monotonic()
            info = dict(stage=self.stage, timing="late" if "minutes" in partial else "early",
                        elapsed_ms=ms(now - self.start))
            if self.stage == "health":
                info["deadline_reached"] = now >= self.deadline
                probes = {}
                for name in self.names:
                    if name not in self.calls:
                        probes[name] = dict(status="not_started")
                        continue
                    status, start, end = self.calls[name]
                    if start >= self.deadline:
                        status = "no_budget"
                    elif end is not None and end >= self.deadline and status == "done":
                        status = "late"
                    probes[name] = dict(status=status, start_ms=ms(start - self.start),
                                        elapsed_ms=ms((now if end is None else end) - start))
                info["probes"] = probes
            return info


def health(engine, ids, deadline, progress=None):
    progress = progress or ProbeProgress()

    def read(*args, timeout=90, **kwargs):
        return engine.call(*args, timeout=min(timeout, remaining(deadline)), **kwargs)

    def outbox_age():
        return int(read("exec", "-i", "-w", "/home/frappe/frappe-bench", ids["backend"],
                        "env/bin/python", "-B", "-", timeout=45,
                        payload=Path(__file__).with_name("e1-outbox.py").read_bytes()))

    # Logs can predate a stop. Require both live containers as well as recent completions.
    def running(name):
        try:
            rows = json.loads(read("container", "inspect", ids[name]), object_pairs_hook=unique)
            require(isinstance(rows, list) and len(rows) == 1 and rows[0]["Id"] == ids[name],
                    "Unexpected service inspection")
            state = rows[0]["State"]
        except (IndexError, KeyError, TypeError, RecursionError):
            raise ValueError("Missing service state") from None
        require(isinstance(state, dict) and all(type(state.get(flag)) is bool
                for flag in ("Running", "Paused", "Restarting")), "Invalid service state")
        return state["Running"] and not state["Paused"] and not state["Restarting"]

    # The existing health thread reads logs and inspects both services in order.
    # Two more readers share its absolute deadline, including time spent queued.
    with ThreadPoolExecutor(max_workers=2) as readers:
        outbox = readers.submit(progress.run, "outbox", outbox_age)
        mysql = readers.submit(progress.run, "db", read, "exec", ids["db"], "mariadb",
                               "--defaults-extra-file=/var/lib/mysql/.my-healthcheck.cnf",
                               "-NB", "-e", "SELECT @@version,@@log_bin,@@sync_binlog,@@read_only")
        redis = [readers.submit(progress.run, name, read, "exec", ids[name], "redis-cli", "ping")
                 for name in ("redis-queue", "redis-cache")]
        worker_log = progress.run("worker_logs", read, "logs", "--since", "5m", "--tail", "600",
                                  ids["worker"], raw=True)
        worker = worker_log.count(b"Job OK")
        scheduled = sum(b"scheduled_job" in line and b"Job OK" in line for line in worker_log.splitlines())
        worker_up = progress.run("worker", running, "worker")
        scheduler_up = progress.run("scheduler", running, "scheduler")
        db = mysql.result()
        queue, cache = (probe.result() for probe in redis)
        age = outbox.result()
    remaining(deadline)
    # Never echo unexpected command output (including Redis authentication errors).
    ready = db_ready(db)
    emit_sample(dict(mysql=db if ready else "INVALID", queue="PONG" if queue == "PONG" else "INVALID",
                     cache="PONG" if cache == "PONG" else "INVALID", worker_jobs_ok=worker,
                     scheduled_log_entries=scheduled, worker_running=worker_up, scheduler_running=scheduler_up))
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


def archive_deadlines(directory, record, *, for_window=False):
    # Pin the owner observed at startup, even if the same image is reused.
    owner = record.get("token")
    require(isinstance(owner, str) and re.fullmatch("[0-9a-f]{64}", owner), "Invalid B01 owner")
    return b01_archive.deadlines(directory, record["image_id"], owner=owner, for_window=for_window)


@cache
def pair_reader():
    # Keep one implementation throughout the window. Never cache an archive result.
    return runpy.run_path(str(Path(__file__).with_name("e1-b01-continuity.py")))["inspect_pair"]


def generation_pair(directory, record, expected=None):
    """Only explicit five-minute windows require the same official backup and journal."""
    keys = ("snapshot", "cutoff", "pair_sha256")
    image = record["image_id"]
    require(directory == local.STATE / ("b01-" + image[7:19]), "Wrong B01 directory")
    if expected is not None:
        require(isinstance(expected, dict) and set(expected) == set(keys)
                and all(expected[k] is not None for k in keys), "Incomplete generation")
    pair = pair_reader()(image, record["project"], **(expected or {}))
    require(pair["current"] and window_owner(directory, image) == record, "Missing generation or changed owner")
    selected = {k: pair[k] for k in keys}
    require(selected == expected if expected is not None else pair["window_ready"],
            "Changed generation or insufficient reserve")
    return selected, pair["backup_due"], pair["binlog_due"]


def measure(engine, record, minutes, *, partial=None, progress=None, generation=None):
    progress = progress or ProbeProgress()
    progress.enter("inventory")
    try:
        ids = b01.verify_inventory(engine.ownership(record), record)
    except (LookupError, AttributeError, TypeError):
        # Docker inspect may exit successfully with empty or malformed JSON.
        raise ValueError("Invalid service inventory") from None
    progress.enter("tls")
    ctx, expires = test_tls(engine.directory)
    progress.enter("warmup")
    status, warmup = ping(ctx)
    print(json.dumps(dict(project=record["project"], image=record["image_id"], ping_status=status, warmup_ms=warmup)),
          flush=True)
    require(status == 200, "No HTTPS ping")
    if not minutes:
        return
    progress.enter("http")
    first = int(time.time()//60)*60 + 60
    if generation is not None:
        require(minutes == 5 and generation["snapshot"] + b01_archive.FRESH_SECONDS >= first + 360,
                "Insufficient generation reserve after warmup")
    samples = []
    totals = []
    errors = 0
    invalid = 0
    for end in range(first+60, first+minutes*60+1, 60):
        sleep = end-60-time.time()
        if sleep>0:
            time.sleep(sleep)
        if end == first+minutes*60:
            # The next minute boundary expires this window. Reserve the final
            # 30 seconds for archive verification, stats and publication.
            window_deadline = monotonic() + min(120, end + 60 - time.time())
            health_deadline = window_deadline - 30
            progress.deadline = health_deadline
            progress.enter("health")
            services = ThreadPoolExecutor(max_workers=1).submit(health, engine, ids, health_deadline, progress)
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
        emit_sample(vars(sample))
        samples.append(sample)
    # Preserve measured aggregates before awaiting independent service probes.
    report = dict(transport_errors=errors, invalid_replies=invalid, operator_notified=False)
    totals.sort()
    if totals:
        report["latency_ms"] = {"p"+str(p):totals[math.ceil(p/100*len(totals))-1] for p in (50,95,99)}
    if partial is not None:
        partial.update(report, minutes=[vars(sample) for sample in samples])
    db, queue, cache, worker, scheduled, age, checked = services.result(timeout=max(0, health_deadline - monotonic()))
    observed = int(time.time())
    require(0 <= observed-checked <= 120,"Stale service probes")
    progress.enter("archives")
    if generation is None:
        backup_due, binlog_due = archive_deadlines(engine.directory, record, for_window=True)
    else:
        selected, backup_due, binlog_due = generation_pair(engine.directory, record, generation)
        report["generation"] = selected
    inputs = dict(live=last_status == 200, db=bool(db),
            queue=queue=="PONG" and cache=="PONG",optional=bool(worker and scheduled),
            outbox_seconds=age,backup_due=backup_due,binlog_due=binlog_due, tls_expires=expires)
    progress.enter("assessment")
    result = monitoring.evaluate(now=observed, operation="read", minutes=samples, **inputs)
    # No archived binlog or backup before the first restoration exercise.
    report.update(assessment=result, messenger_outbox_age_s=age, health_epoch=checked, window_epoch=observed,
                  scope="ping, one worker, messenger outbox; no offsite evidence")
    if partial is not None:
        partial.update(report)
        require("NO_TRAFFIC" not in result["alerts"], "Incomplete observation")
    progress.enter("stats")
    raw = engine.call("stats","--no-stream","--format","{{.Name}} {{.CPUPerc}} {{.MemUsage}}", *ids.values(),
                      timeout=remaining(window_deadline))
    report["docker_stats_snapshot"] = stats_snapshot(raw, record["project"])
    remaining(window_deadline)
    progress.enter("receiver")
    path = engine.directory / ("obs-"+str(observed)+".json")
    local.save_new(path,report)
    require(local.read_json(path)==report,"Local receiver failed")
    if partial is None:
        print(json.dumps(report))
    return report, dict(inputs=inputs, minutes=[vars(m) for m in samples], stats=report["docker_stats_snapshot"],
                        health_epoch=checked, window_epoch=observed)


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


def observe(directory, record, minutes, *, generation=None):
    # A failed preflight or a lost service probe must not leave the last READY
    # window as the only local signal. Never log response bodies or CLI output.
    partial = {}
    progress = ProbeProgress()
    try:
        return measure(b01.Docker(directory), record, minutes, partial=partial, progress=progress, generation=generation)
    except (OSError, http.client.HTTPException, local.Blocked, ValueError) as error:
        assessment = partial.get("assessment", {})
        alerts = assessment.get("alerts", [])
        if not assessment and any(not row["requests"] for row in partial.get("minutes", ())):
            alerts = ["NO_TRAFFIC"]
        failure = {
            **partial,
            "project": record["project"], "image": record["image_id"],
            "observed": int(time.time()), "operator_notified": False,
            "failure": type(error).__name__, "complete_window": False,
            "diagnostic": progress.failure(partial),
            "assessment": {**assessment, "readiness": "NOT_READY", "alerts": ["PROBE_FAILED", *alerts]},
        }
    publish(directory / f"obs-failed-{time.time_ns()}.json", failure)
    raise SystemExit(1) from None


LIMIT = 16 * 1024


@contextmanager
def local_file(path, write=False):
    flags = (os.O_RDWR | os.O_CREAT) if write else os.O_RDONLY
    fd = os.open(local.checked(path), flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "r+b" if write else "rb", buffering=0) as stream:
        meta = os.fstat(fd)
        require(stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1 and meta.st_uid == os.getuid(),
                "Unexpected observation file")
        yield stream


def bounded_json(stream, *, published=False):
    stream.seek(0)
    raw = stream.read(LIMIT + 1)
    if not raw:
        raise EOFError
    require(len(raw) <= LIMIT, "Oversized observation")
    if published:
        require(raw.endswith(b"\n"), "Unconfirmed observation")
    return json.loads(raw.decode(), object_pairs_hook=unique)


def window_owner(directory, image):
    with local_file(directory / "owner.json") as stream:
        record = bounded_json(stream)
    require(record["kind"] == "b01" and record["stage"] == "ready" and record["image_id"] == image
            and re.fullmatch("saures-frappe-[0-9a-f]{12}", record["project"])
            and re.fullmatch("[0-9a-f]{64}", record["token"]), "Unexpected observation owner")
    return record


def assess_current(data, owner):
    fields = {"image", "project", "owner_sha256", "started", "clock_ns", "window_epoch",
              "health_epoch", "inputs", "minutes", "stats"}
    if "generation" in data:
        fields.add("generation")
    require(set(data) == fields and
            data["image"] == owner["image_id"] and data["project"] == owner["project"] and
            data["owner_sha256"] == sha256(owner["token"].encode()).hexdigest(), "Wrong observation")
    started, clock, observed, checked = (data[k] for k in ("started", "clock_ns", "window_epoch", "health_epoch"))
    now = int(time.time())
    elapsed = time.monotonic_ns() - clock
    require(all(type(t) is int and t > 0 for t in (started, clock, observed, checked))
            and elapsed >= 0 and abs((now - started) * 10**9 - elapsed) <= 10**9
            and started <= observed - observed % 60 - 300
            and observed - observed % 60 - 60 <= checked <= observed <= now, "Invalid clock")
    # monitoring.evaluate requires the last five complete UTC minutes. Do not
    # slide the saved window forward or extend it by touching the file.
    if now // 60 != observed // 60 or now - checked > 120:
        raise TimeoutError
    rows = data["minutes"]
    require(isinstance(rows, list) and len(rows) == 5 and all(m["requests"] > 0 for m in rows),
            "Incomplete observation")
    require(isinstance(data["stats"], list) and len(data["stats"]) == 8, "Missing statistics")
    stats_snapshot("\n".join(data["stats"]), owner["project"])
    require(data["inputs"]["binlog_due"] <= data["inputs"]["backup_due"] <= observed + b01_archive.FRESH_SECONDS,
            "Invalid archive deadlines")
    if "generation" in data:
        generation = data["generation"]
        first = observed - observed % 60 - 300
        require(0 < generation["snapshot"] <= generation["cutoff"] <= first
                and first + 360 <= data["inputs"]["binlog_due"] == data["inputs"]["backup_due"]
                == generation["snapshot"] + b01_archive.FRESH_SECONDS, "Unbound generation deadlines")
    return monitoring.evaluate(now=now, operation="read", minutes=[monitoring.Minute(**m) for m in rows],
                               **data["inputs"])


def window_status(directory, image, minutes, *, pin_generation=False):
    """None reads the latest window. An interrupted writer leaves no previous READY to reuse."""
    try:
        writing = minutes is not None
        owner = window_owner(directory, image)
        with local_file(directory / "obs-current.json", writing) as stream:
            fd = stream.fileno()
            fcntl.flock(fd, (fcntl.LOCK_EX if writing else fcntl.LOCK_SH) | fcntl.LOCK_NB)
            require(not os.fstat(fd).st_mode & 0o077, "Public observation file")
            if writing:
                stream.truncate(0)
                os.fsync(fd)
                started, clock = int(time.time()), time.monotonic_ns()
                if pin_generation:
                    require(minutes == 5, "Expected five minutes")
                    generation, _, _ = generation_pair(directory, owner)
                    result = observe(directory, owner, minutes, generation=generation)
                else:
                    result = observe(directory, owner, minutes)
                if minutes == 0:
                    return  # TLS and warm-up only.
                report, data = result
                if pin_generation:
                    require(report["generation"] == generation, "Missing measured generation")
                    data["generation"] = generation
                data.update(image=image, project=owner["project"], started=started, clock_ns=clock,
                            owner_sha256=sha256(owner["token"].encode()).hexdigest())
                require(window_owner(directory, image) == owner, "Owner changed")
                assess_current(data, owner)
                raw = json.dumps(data).encode()
                try:
                    require(len(raw) < LIMIT and stream.write(raw) == len(raw), "Incomplete publication")
                    os.fsync(fd)
                    require(bounded_json(stream) == data, "Observation read-back failed")
                    # The capture can expire while stats or fsync are in progress.
                    report["assessment"] = assess_current(data, owner)
                    # A killed writer releases flock even if the JSON is complete.
                    # Commit only after durability, read-back and a fresh assessment.
                    require(stream.write(b"\n") == 1, "Missing publication marker")
                    os.fsync(fd)
                    # The final sync can outlast a window or an owner change.
                    # Reject and clear the record while we still hold the lock.
                    require(window_owner(directory, image) == owner, "Owner changed")
                    if pin_generation:
                        generation_pair(directory, owner, generation)
                    report["assessment"] = assess_current(data, owner)
                    print(json.dumps(report), flush=True)
                except BaseException:
                    stream.truncate(0)
                    raise
                return
            data = bounded_json(stream, published=True)
            require(isinstance(data, dict) and window_owner(directory, image) == owner, "Owner changed")
            extra = {}
            if pin_generation or "generation" in data:
                # A pinned window stays pinned even when read with plain --current.
                require(isinstance(data.get("generation"), dict), "Unpinned observation")
                assess_current(data, owner)  # Reject stale windows before reading any archive parts.
                generation, backup, journal = generation_pair(directory, owner, data["generation"])
                require((backup, journal) == (data["inputs"]["backup_due"], data["inputs"]["binlog_due"]),
                        "Changed generation deadlines")
                extra["generation"] = generation
            assessment = assess_current(data, owner)
            print(json.dumps(dict(current=True, image=image, project=owner["project"], operator_notified=False,
                                  window_epoch=data["window_epoch"], health_epoch=data["health_epoch"],
                                  assessment=assessment, **extra)), flush=True)
            if assessment["alerts"]:
                raise SystemExit(1)
    except (OSError, local.Blocked, ValueError, TypeError, LookupError, RecursionError, EOFError, KeyboardInterrupt) as exc:
        reason = {TimeoutError: "stale", BlockingIOError: "busy", FileNotFoundError: "missing",
                  EOFError: "incomplete", KeyboardInterrupt: "interrupted"}.get(type(exc), "invalid")
        try:
            print(json.dumps(dict(current=False, operator_notified=False, reason=reason,
                                  assessment=dict(readiness="NOT_READY", alerts=["PROBE_FAILED"]))), flush=True)
        except (OSError, ValueError):
            pass
        raise SystemExit(1) from None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--minutes", choices=(0,5), type=int, default=5)
    mode.add_argument("--current", action="store_true", help="Check the latest B01 window without Docker or network")
    mode.add_argument("--freshness", action="store_true",
                      help="Check local backup and binlog deadlines now and require a private QA receipt")
    parser.add_argument("--pin-generation", action="store_true",
                        help="Require a single authenticated B01 backup + binlog for five minutes or --current")
    args = parser.parse_args()
    if args.pin_generation and (args.freshness or args.minutes == 0):
        parser.error("--pin-generation requires a five-minute window or --current")
    if not re.fullmatch("sha256:[0-9a-f]{64}", args.image):
        parser.error("Exact image required")
    directory = local.STATE/("b01-"+args.image[7:19])
    if args.freshness:
        r = local.read_json(directory/"owner.json")
        require(r["kind"]=="b01" and r["stage"]=="ready" and r["image_id"]==args.image,"Wrong B01")
        freshness(directory, r)
    else:
        window_status(directory, args.image, None if args.current else args.minutes, pin_generation=args.pin_generation)
