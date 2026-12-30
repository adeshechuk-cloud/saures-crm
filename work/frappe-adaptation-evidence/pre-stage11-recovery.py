"""Offline rehearsal for synthetic B01 only. Run from SAURES-CRM-frappe, after QA."""
import argparse
import gzip
import io
import json
import os
from pathlib import Path
import re
import secrets
import sys
import tarfile
from time import monotonic, sleep, time
import urllib.parse

sys.path.insert(0, str(Path("infra").resolve()))
import b01
import b01_archive
import local


PYTHON = "/home/frappe/frappe-bench/env/bin/python"
DB_AUTH = """set -eu
umask 077
cnf=$(mktemp /dev/shm/b01.XXXXXX)
trap 'rm -f "$cnf"' EXIT
printf '[client]\\nuser=root\\npassword=%s\\n' "$(cat /run/saures-secret/db-root)" >"$cnf"
"""
SQL = 'mariadb --defaults-extra-file="$cnf" -NB'
CONFIG = "saures-test.localhost/site_config.json"
# Store only the closed project's site config and ordinary uploaded files.
SNAPSHOT = """
import json, os, sys, tarfile
from pathlib import Path
sys.path.insert(0, "/opt/saures")
import ops
os.chdir(ops.SITES)
if ops.site_config().get("saures_b01") != 1 or ops.site_config()["saures_local_owner"] != ops.owner():
    raise RuntimeError("Not this B01")
with tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz") as t:
    for path in ("common_site_config.json", "apps.txt", ops.SITE+"/site_config.json",
                 ops.SITE+"/public/files", ops.SITE+"/private/files"):
        if Path(path).exists():
            t.add(path)
"""
RESTORE = """
import os, sys, tarfile
sys.path.insert(0, "/opt/saures")
import ops
ops.dbroot()
if ops.SITE_DIR.exists():
    raise RuntimeError("New destination only")
os.chdir(ops.SITES)
with tarfile.open(fileobj=sys.stdin.buffer, mode="r|gz") as t:
    for info in t:
        if not (info.isreg() or info.isdir()):
            raise RuntimeError("Unexpected archive member")
        t.extract(info, filter="data")
for subdir in ("logs", "locks", "private/backups", "private/files", "public/files"):
    (ops.SITE_DIR/subdir).mkdir(exist_ok=True, parents=True)
site = ops.site_config()
if site.get("saures_b01") != 1:
    raise RuntimeError("Wrong backup")
site.update(saures_local_owner=ops.owner())
ops.write_json(ops.SITE_DIR/"site_config.json", site)
"""
INVENTORY = """
import json, hashlib, sys
sys.path.insert(0, "/opt/saures")
import ops
db = ops.connect().db
rows = {}
for table in ("User", "Has Role", "CRM Invitation", "Saures Creation Receipt", "Saures Lead Conversion", "Contact", "CRM Deal", "CRM Lead", "CRM Call Log", "Communication",
              "Saures Messenger Message", "Saures Messenger Dialog", "CRM Task", "File", "Saures Counterparty",
              "Comment", "Version", "FCRM Note", "Saures Messenger Account"):
    values = db.sql("SELECT * FROM `tab" + table + "` ORDER BY name")
    rows[table] = [len(values), hashlib.sha256(repr(values).encode()).hexdigest()]
for folder in ("private/files", "public/files"):
    files = [hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((ops.SITE_DIR/folder).rglob("*")) if p.is_file()]
    rows[folder] = [len(files), hashlib.sha256(repr(files).encode()).hexdigest()]
from saures_crm import telephony
from saures_crm.counterparty import api
calls = db.sql("SELECT name FROM `tabCRM Call Log` WHERE saures_audio IS NOT NULL AND saures_audio != '' ORDER BY name")
audio = [hashlib.sha256(telephony.audio_bytes(telephony.call_doc(row[0]))).hexdigest() for row in calls]
rows["decoded_audio"] = [len(audio), hashlib.sha256(repr(audio).encode()).hexdigest()]
parties = db.sql("SELECT name FROM `tabSaures Counterparty` WHERE display_name LIKE 'qa11%' ORDER BY name")
cards = []
for row in parties:
    page = api.interactions(api.CP, row[0])
    events = list(page["events"])
    while page["next_cursor"]:
        page = api.interactions(api.CP, row[0], cursor=page["next_cursor"])
        events.extend(page["events"])
        if len(events) > 5000:
            raise RuntimeError("Pagination limit")
    cards.append(events)
rows["qa_events"] = [sum(map(len,cards)), ""]
rows["qa_cards"] = [len(cards),hashlib.sha256(json.dumps(cards,default=str,sort_keys=True).encode()).hexdigest()]
print(json.dumps(rows, sort_keys=True))
"""


def require(test, message):
    if not test:
        raise ValueError(message)


def sql(engine, database, script, query=SQL, *, timeout=240):
    return engine.call("exec", "-i", database, "bash", "-c", DB_AUTH+query,
                       payload=script if isinstance(script, bytes) else script.encode(), raw=True, timeout=timeout)


def op(engine, record, lock, script, payload=None, *, timeout=480):
    return engine.compose(record, lock, "run", "--rm", "-T", "--no-deps",
                          "--entrypoint", PYTHON, "ops", "-c", script,
                          payload=payload, raw=True, timeout=timeout)


def containers(engine, record):
    return container_ids(engine.ownership(record)["container"])


def container_ids(rows):
    ids = {row["Config"]["Labels"]["com.docker.compose.service"]: row["Id"] for row in rows}
    require(len(ids) == len(rows) == len(set(ids.values())), "Duplicate recovery service or ID")
    return ids


def require_stopped(engine, record, expected, previous=None):
    # A missing container is not proof that the original writer was stopped.
    rows = engine.ownership(record)["container"]
    require(b01.STORAGE.keys() <= expected.keys() and container_ids(rows) == expected,
            "Recovery inventory changed")
    starts = {}
    for row in rows:
        state = row["State"]
        require(state.get("Status") == "exited" and state.get("Running") is False
                and state.get("Restarting") is False
                and row["HostConfig"]["RestartPolicy"]["Name"] in ("", "no"),
                "Recovery service not safely stopped")
        # A manual start followed by a stop preserves the ID and can leave RestartCount at zero.
        started = state.get("StartedAt")
        require(isinstance(started, str) and re.fullmatch(
            r"[1-9]\d{3}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z", started), "Missing recovery start time")
        starts[row["Id"]] = started
        if row["Config"]["Labels"]["com.docker.compose.service"] in b01.STORAGE:
            require(state.get("ExitCode") == 0, "Unclean storage shutdown")
    require(previous is None or starts == previous, "Recovery service restarted while fenced")
    return starts


# Redis 7.2 / RQ 2.6.1 on the dedicated B01 queue. Read one atomic view: a
# dequeue can move work between the list, the intermediate list and the worker.
# Bound both the keyspace and SCAN iterations while Redis runs this script.
RQ_PROBE = """
if redis.call('DBSIZE') > 4096 then return 'LIMIT' end
local job = ARGV[1]
local origin = 'home-frappe-frappe-bench:short'
local queue = 'rq:queue:' .. origin
local probe = 'rq:job:' .. job
if job ~= '' and (redis.call('HGET', probe, 'origin') ~= origin
    or redis.call('HGET', probe, 'status') ~= 'queued'
    or redis.call('LLEN', queue) ~= 1 or redis.call('LINDEX', queue, 0) ~= job)
then return 'MISSING' end
local cursor = '0'
for page = 1, 64 do
    local scan = redis.call('SCAN', cursor, 'MATCH', 'rq:*', 'COUNT', 128)
    cursor = scan[1]
    for _, key in ipairs(scan[2]) do
        local group = string.match(key, '^rq:([^:]+)')
        if group == 'wip' or group == 'execution' or group == 'executions' or group == 'intermediate'
            or (group == 'queue' and (job == '' or key ~= queue)) then
            return 'BUSY'
        elseif group == 'worker' then
            local current = redis.call('HGET', key, 'current_job')
            if (current and current ~= '') or redis.call('HGET', key, 'state') == 'busy' then
                return 'BUSY'
            end
        elseif group == 'job' and redis.call('TYPE', key).ok == 'hash' then
            local status = redis.call('HGET', key, 'status')
            if status == 'started' or (status == 'queued' and (job == '' or key ~= probe)) then
                return 'BUSY'
            end
        end
    end
    if cursor == '0' then return job == '' and 'IDLE' or 'PROBE' end
end
return 'LIMIT'
"""


def pending_probe(engine, redis, job=None, *, timeout=10, draining=False):
    """Only the drill may retain its single queued ping. Never expose job contents."""
    if job is not None:
        require(re.fullmatch(r"saures-test\.localhost\|\|restore-[a-f0-9]{20}", job), "Invalid recovery job")
    reply = engine.call("exec", redis, "redis-cli", "--raw", "EVAL_RO", RQ_PROBE, "0", job or "",
                        raw=True, timeout=timeout)
    if reply == b"BUSY\n" and draining:
        return False
    require(reply != b"BUSY\n", "Queue or worker busy")
    require(reply == (b"IDLE\n" if job is None else b"PROBE\n"), "RQ state not confirmed")
    return True


def queue_snapshot(source, cache, *, timeout=120, check=False):
    # A previous dump.rdb can still exist after a Redis error reply.
    require(source.call("exec", cache, "redis-cli", "--raw", "SAVE", timeout=timeout) == "OK",
            "Redis snapshot not confirmed")
    if check:
        source.call("exec", cache, "redis-check-rdb", "/data/dump.rdb", timeout=timeout)
    rdb = source.call("exec", cache, "cat", "/data/dump.rdb", raw=True, timeout=timeout)
    require(rdb.startswith(b"REDIS"), "Missing queue data")
    return rdb


def wait_ping(directory, *, timeout=90, attempts=16):
    # The macOS Python 3.9 LibreSSL does not accept this exact leaf as a trust
    # anchor. Use curl's local trust file and prohibit proxies and redirects.
    query = ["/usr/bin/curl","-q","--silent","--show-error","--fail","--noproxy","*",
             "--max-time",str(timeout),"--cacert",str(directory/"server.crt")]
    for attempt in range(attempts):
        try:
            raw = local.run(query + ["--max-filesize", "1024", "--write-out", "\n%{http_code}",
                                     "https://127.0.0.1:18811/api/method/ping"], raw=True)
            body, _, status = raw.rpartition(b"\n")
            if (status == b"200" and len(body) <= 1024
                    and json.loads(body, object_pairs_hook=tuple) == (("message", "pong"),)):
                break
        except (ValueError, local.Blocked):
            pass
        sleep(2)
    else:
        raise ValueError("HTTPS not ready")
    return query


def get_login(directory, admin):
    query = wait_ping(directory)
    body = urllib.parse.urlencode(dict(usr="Administrator", pwd=admin))
    reply = local.run(query+["--data-binary","@-","https://127.0.0.1:18811/api/method/login"],payload=body.encode())
    require(json.loads(reply).get("message") == "Logged In", "Login")


def database_dump(source, database, dbname, **options):
    return sql(source, database, b"", 'mariadb-dump --defaults-extra-file="$cnf" '
               '--single-transaction --master-data=2 --hex-blob --databases '+dbname, **options)


def archive_binlog(source, record, lock, snapshot, *, trial=False):
    """Read a bounded prefix of existing local logs, without stopping writers or rotating logs."""
    require(record["kind"] == "b01" and record["stage"] == "ready" and record["restricted"]
            and record["image_id"] == lock["app_id"] == lock["app_tag"], "Wrong B01")
    base = local.checked(source.directory / "idle-trials") if trial else source.directory
    folder, parts, _, _ = b01_archive.read_snapshot(
        base, lock["app_id"], snapshot, backup_only=True, owner=record["token"])
    suffix, pos, previous = b01_archive.checkpoint(b01_archive.unpack(parts["dump"]))
    require(re.fullmatch(rb"\d{6}", suffix) and int(pos) >= 4, "Invalid base binlog position")
    resources = source.ownership(record)
    ids = b01.verify_inventory(resources, record)
    database = ids["db"]

    def epoch(rows):
        row, = [r for r in rows if r["Id"] == database]
        state = row["State"]
        require(state["Status"] == "running" and not state["Paused"] and not state["Restarting"]
                and state["StartedAt"], "MariaDB not stable")
        return state["StartedAt"]

    started = epoch(resources["container"])
    cutoff = int(time())
    require(snapshot <= cutoff < snapshot + b01_archive.FRESH_SECONDS, "Full backup expired")
    end = sql(source, database, "SHOW MASTER STATUS;", timeout=15).split()
    require(len(end) >= 2 and re.fullmatch(rb"b01-bin\.\d{6}", end[0]) and end[1].isdigit(),
            "No binlog boundary")
    first, last, stop = int(suffix), int(end[0][-6:]), int(end[1])
    require(0 <= last-first < 8 and stop > 4 and (last > first or stop > int(pos)), "No bounded binlog range")
    names = ["b01-bin.%06d" % n for n in range(first, last+1)]
    sizes = {}
    for row in sql(source, database, "SHOW BINARY LOGS;", timeout=15).splitlines():
        name, length, *_ = row.decode("ascii").split()
        require(name not in sizes and length.isdigit(), "Ambiguous binlog inventory")
        sizes[name] = int(length)
    require(all(name in sizes for name in names) and sizes[names[0]] >= int(pos)
            and sizes[names[-1]] >= stop and sum(sizes[n] for n in names[:-1])+stop-int(pos)
            <= local.MAX_PAYLOAD//2, "Binlog range absent or too large")
    positions = (f"SELECT BINLOG_GTID_POS('{names[0]}',{int(pos)}), BINLOG_GTID_POS('{names[-1]}',{stop}),"
                 " @@global.server_id, @@global.binlog_checksum, @@global.binlog_format;")
    bounds = sql(source, database, positions, timeout=15).split()
    require(len(bounds) == 5 and bounds[0] == b"0-11-%d" % previous and bounds[2:] == [b"11", b"CRC32", b"ROW"]
            and re.fullmatch(rb"0-11-\d+", bounds[1]) and int(bounds[1][5:]) > previous,
            "Binlog GTID or source mismatch")
    replay = sql(source, database, b"", "cd /var/lib/mysql; mariadb-binlog --no-defaults --verify-binlog-checksum "
                 f"--start-position={int(pos)} --stop-position={stop} " + " ".join(names), timeout=90)
    proof = b""
    if re.search(rb"end_log_pos\s+0\s+CRC32|CRC32 0x[\da-fA-F]{8}\s+Query\s", replay):
        for name in names:
            begin = int(pos) if name == names[0] else 4
            finish = stop if name == names[-1] else sizes[name]
            rows = sql(source, database, f"SHOW BINLOG EVENTS IN '{name}' FROM {begin} LIMIT 10001;", timeout=30)
            raw = source.call("exec", database, "dd", "if=/var/lib/mysql/"+name, "iflag=skip_bytes,count_bytes",
                              "bs=65536", f"skip={begin}", f"count={finish-begin}", "status=none", raw=True, timeout=30)
            proof += b01_archive.event_index(name, begin, finish, rows, raw,
                                             database=("saures_test_" + record["token"][:12]).encode())
    require(sql(source, database, positions, timeout=15).split() == bounds, "Binlog range changed")
    current = source.ownership(record)
    require(b01.verify_inventory(current, record) == ids and epoch(current["container"]) == started,
            "MariaDB restarted during binlog read")
    header = b"-- B01 cutoff %s %d %s\n" % (end[0], stop, bounds[1])
    payload = gzip.compress(header + proof + replay)
    require(b01_archive.read_snapshot(base, lock["app_id"], snapshot, backup_only=True,
                                      owner=record["token"]) == (folder, parts, snapshot, snapshot),
            "Base backup changed")
    transactions = b01_archive.publish_tail(folder, lock, parts, snapshot, cutoff, payload)
    return dict(source=record["project"], image=lock["app_id"], archive=folder.name, snapshot=snapshot,
                backup_due=snapshot+b01_archive.FRESH_SECONDS, binlog_due=cutoff+b01_archive.FRESH_SECONDS,
                cutoff=cutoff, segments=len(names), transactions=transactions, read_back=True, bytes=len(payload))


class BackupDocker(b01.Docker):
    """Bound nested Docker CLI calls, including ownership checks inside Compose."""
    deadline = None

    def call(self, *args, **kwargs):
        if self.deadline is not None:
            remaining = self.deadline - monotonic()
            if remaining <= 0:
                raise local.Blocked("Backup command budget expired")
            kwargs["timeout"] = min(remaining, kwargs.get("timeout", 120))
        return super().call(*args, **kwargs)

    def ownership(self, record, *, fresh=False):
        # The shared checker also handles provisioning, when some resources
        # may be absent. Backups require the complete B01 compose inventory.
        try:
            resources = super().ownership(record, fresh=fresh)
        except (AttributeError, KeyError, TypeError):
            local.refuse("Malformed backup ownership")
        if fresh:
            return resources
        prefix = record["project"] + "_"
        volumes = {prefix + name for name in ("sites", "logs", "db-data", "db-secret", "redis-queue")}
        if {row["Name"] for row in resources["volume"]} != volumes:
            local.refuse("Unexpected backup volumes")
        expected = {"local": True, "ingress": False}
        for row in resources["network"]:
            role = row["Labels"]["com.docker.compose.network"]
            if (role not in expected or row.get("Name") != prefix + role
                    or row.get("Internal") is not expected[role]):
                local.refuse("Unexpected backup network")
            del expected[role]
        if expected:
            local.refuse("Missing backup network")
        return resources

    def resource_list(self, kind, project):
        # Keep local.Docker.ownership's label, subnet and name collision checks.
        # One inspect per type, with fresh full IDs even when prefixes coincide.
        args = {"container": ("ps", "-a", "--no-trunc"), "network": ("network", "ls", "--no-trunc"),
                "volume": ("volume", "ls")}[kind]
        field, fmt, valid = (("Name", "{{.Name}}", r"[A-Za-z0-9][A-Za-z0-9_.-]*") if kind == "volume"
                             else ("Id", "{{.ID}}", r"[a-f0-9]{64}"))
        keys = self.call(*args, "--filter", "label=com.docker.compose.project=" + project,
                         "--format", fmt).splitlines()
        if not keys:
            return []
        if len(set(keys)) != len(keys) or any(not re.fullmatch(valid, key) for key in keys):
            local.refuse("Invalid or duplicate backup resource")

        def unique(pairs):
            row = dict(pairs)
            if len(row) != len(pairs):
                local.refuse("Duplicate backup inspection field")
            return row

        try:
            rows = json.loads(self.call(kind, "inspect", *keys), object_pairs_hook=unique)
        except (ValueError, RecursionError):
            local.refuse("Invalid backup inspection")
        if not isinstance(rows, list) or len(rows) != len(keys) or not all(
                isinstance(row, dict) and isinstance(row.get(field), str) for row in rows):
            local.refuse("Incomplete backup inspection")
        by_key = {row[field]: row for row in rows}
        if by_key.keys() != set(keys):
            local.refuse("Backup resource identity changed")
        return [by_key[key] for key in keys]


def backup_only(source, record, lock):
    """One planned interruption of application writers. No standby or replay."""
    require(record["kind"] == "b01" and record["stage"] == "ready" and record["restricted"]
            and record["image_id"] == lock["app_id"] == lock["app_tag"], "Wrong B01")
    source.deadline = monotonic() + 45
    resources = source.ownership(record)
    ids = b01.verify_inventory(resources, record)
    writers = ("frontend", "backend", "websocket", "scheduler", "worker")
    started = {row["Id"]: row["State"]["StartedAt"] for row in resources["container"]}
    attempted = set()
    resumed = set()
    snapshot_requested = False
    db, queue = ids["db"], ids["redis-queue"]
    dbname = "saures_test_" + record["token"][:12]

    def stopped_writers(resources=None, *, returning=False):
        rows = (source.ownership(record) if resources is None else resources)["container"]
        if returning and snapshot_requested and len(rows) == len(ids)+1:
            # Only our exact read-only one-off may still be exiting after timeout.
            rows = list(rows)
            for row in rows:
                config = row["Config"]
                labels = config["Labels"]
                if (labels["com.docker.compose.service"] == "ops"
                        and labels.get("com.docker.compose.oneoff") in ("True", "true")
                        and labels.get("com.docker.compose.project") == record["project"]
                        and labels.get(local.LABEL) == record["token"]
                        and row["Image"] == record["image_id"]
                        and config.get("Entrypoint") == [PYTHON] and config.get("Cmd") == ["-c", SNAPSHOT]):
                    rows.remove(row)
                    break
        require(container_ids(rows) == ids, "Backup inventory changed")
        stopped = set()
        for row in rows:
            name = row["Config"]["Labels"]["com.docker.compose.service"]
            state = row["State"]
            require(state.get("Paused") is False and state.get("Restarting") is False
                    and row["HostConfig"]["RestartPolicy"]["Name"] in ("", "no")
                    and re.fullmatch(r"[1-9]\d{3}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z", state["StartedAt"] or "")
                    and (state["StartedAt"] == started[row["Id"]]
                         or (returning and name in resumed and state["Running"])), "Backup service changed")
            if state["Status"] == "exited" and state["Running"] is False and name in attempted:
                require(returning or state["ExitCode"] in (0, 143), "Unclean application stop")
                stopped.add(name)
            else:
                require(state["Status"] == "running" and state["Running"] is True, "Backup service unavailable")
        return stopped

    def return_state():
        # Ambiguous CLI timeouts require a new, independently bounded inspection.
        for attempt in range(3):
            source.deadline = monotonic() + 15
            try:
                current = source.ownership(record)
                if monotonic() >= source.deadline:
                    raise local.Blocked("Source return inspection timed out")
                break
            except local.Blocked:
                if attempt == 2:
                    raise
        stopped = stopped_writers(current, returning=True)
        for row in current["container"]:
            name = row["Config"]["Labels"]["com.docker.compose.service"]
            if name in resumed and name not in stopped:
                require(row["State"]["StartedAt"] != started[row["Id"]], "Source start unconfirmed")
                started[row["Id"]] = row["State"]["StartedAt"]
                resumed.remove(name)
        return current, stopped

    def resume_group(names, stopped, timeout):
        for _ in range(2):
            pending = [name for name in names if name in stopped]
            if not pending:
                return stopped
            resumed.update(pending)
            source.deadline = monotonic() + timeout
            try:
                source.call("start", *(ids[name] for name in pending), timeout=timeout)
            except local.Blocked:
                pass  # Only the daemon's observed state can confirm a start.
            _, stopped = return_state()
        require(not stopped.intersection(names), "Source services still stopped")
        return stopped

    def budget(limit):
        left = int(source.deadline - monotonic())
        require(left > 0, "Backup pause budget expired")
        return min(limit, left)

    def position():
        return sql(source, db, "SHOW MASTER STATUS;", timeout=budget(10)).split()[:2]

    require(not stopped_writers(resources), "Expected a running B01")
    op(source, record, lock, b01.CHECK, timeout=45)
    # Reject overloaded engines before stopping anything.
    source.deadline = min(source.deadline, monotonic() + 15)
    pending_probe(source, queue)
    require(not stopped_writers(), "B01 changed during preflight")
    pause = monotonic()
    require(pause < source.deadline, "Backup preflight budget expired")
    source.deadline = pause + 180
    print("B01 backup: pausing application writers", flush=True)
    try:
        for names, grace in ((writers[:-1], 30), (writers[-1:], 60)):
            if names == writers[-1:]:
                pending_probe(source, queue, timeout=budget(10))
            require(budget(grace + 15) == grace + 15, "Insufficient shutdown budget")
            attempted.update(names)
            sent = monotonic()
            try:
                source.call("stop", "-t", str(grace), *(ids[name] for name in names), timeout=grace+15)
            except BaseException:
                # A killed CLI does not cancel the daemon's pending stop.
                # An unavailable first inspection must not skip this wait.
                sleep(max(1, grace + 1 - (monotonic() - sent)))
                raise
        require(stopped_writers() == set(writers), "Writers still active")
        pending_probe(source, queue, timeout=budget(10))
        snapshot = int(time())
        before = position()
        rdb = queue_snapshot(source, queue, timeout=max(1, budget(45)//3), check=True)
        pending_probe(source, queue, timeout=budget(10))
        snapshot_requested = True
        files = op(source, record, lock, SNAPSHOT, timeout=budget(60))
        snapshot_requested = False
        data = database_dump(source, db, dbname, timeout=budget(60))
        suffix, offset, _ = b01_archive.checkpoint(data)
        require(before == [b"b01-bin." + suffix, offset] == position(), "Database changed during backup")
        pending_probe(source, queue, timeout=budget(10))
        require(stopped_writers() == set(writers), "Writers changed during backup")
        budget(1)
    finally:
        # Always try to return the same services, even after the collection
        # budget expires. Nginx resolves upstream names at startup, so it is last.
        _, stopped = return_state()
        stopped = resume_group(writers[1:], stopped, 60)
        stopped = resume_group(writers[:1], stopped, 30)
        require(not stopped, "Source services still stopped")
        wait_ping(source.directory, timeout=5, attempts=10)
        final, stopped = return_state()
        require(not stopped, "Backup service changed during return")
        require(b01.verify_inventory(final, record) == ids, "Source return unconfirmed")
    downtime = round(monotonic() - pause, 3)
    require(downtime < 180, "Source return budget expired")
    require(b01_archive.site_config(files)["saures_local_owner"] == record["token"], "Wrong backup site")
    parts = dict(files=files, rdb=rdb, dump=gzip.compress(data))
    name = b01_archive.publish_backup(source.directory, lock, parts, snapshot)
    return dict(source=record["project"], image=lock["app_id"], archive=name, snapshot=snapshot,
                backup_due=snapshot + b01_archive.FRESH_SECONDS, binlog_archived=False,
                read_back=True, source_return_s=downtime, sizes={k: len(v) for k, v in parts.items()})


def marker_interval(source, database, dbname, data):
    """Emit three synthetic markers on a dedicated rehearsal DB across two binary logs."""
    require(re.fullmatch("saures_test_[a-f0-9]{12}", dbname),
            "Wrong rehearsal database")
    first, start = re.search(rb"MASTER_LOG_FILE='(b01-bin\.\d+)', MASTER_LOG_POS=(\d+)", data).groups()
    marker = "b01_" + secrets.token_hex(8)
    cutoff = int(time())
    cut = monotonic()
    last, end = sql(source, database, f"USE {dbname}; CREATE TABLE {marker} (id INT PRIMARY KEY);"
                   f"INSERT INTO {marker} VALUES (1); FLUSH BINARY LOGS;"
                   f"INSERT INTO {marker} VALUES (2); SHOW MASTER STATUS;").split()[:2]
    require(first.startswith(b"b01-bin.") and int(last.split(b".")[-1]) == int(first.split(b".")[-1])+1
            and re.fullmatch(rb"b01-bin\.\d+", last) and end.isdigit(), "Binlog sequence")
    sql(source, database, f"USE {dbname}; INSERT INTO {marker} VALUES (3); FLUSH BINARY LOGS; DROP TABLE {marker};")
    replay = sql(source, database, b"", "cd /var/lib/mysql; mariadb-binlog --no-defaults --verify-binlog-checksum "
                 f"--start-position={int(start)} --stop-position={int(end)} {first.decode()} {last.decode()}")
    require(b"BINLOG" in replay, "Empty binlog replay")
    return marker, cutoff, cut, replay, dict(file=last.decode(), position=int(end))


def restore_storage(target, dst, lock, hosts, restored, dbname, marker):
    """Restore a sealed drill to empty storage without starting an application server."""
    require(re.fullmatch("saures_test_[a-f0-9]{12}", dbname) and re.fullmatch("b01_[a-f0-9]{16}", marker),
            "Invalid recovery database or marker")
    db = hosts["db"]
    sql(target, db, gzip.decompress(restored["dump"]))
    sql(target, db, gzip.decompress(restored["binlog"]))
    require(sql(target, db, f"USE {dbname}; SELECT id FROM {marker} ORDER BY id;") == b"1\n2\n", "PITR marker")
    restore_site_queue(target, dst, lock, hosts, restored, dbname)


def restore_site_queue(target, dst, lock, hosts, restored, dbname, *, script=RESTORE):
    """Populate only an empty rehearsal site and its dedicated queue."""
    db = hosts["db"]
    op(target, dst, lock, script, restored["files"])
    with tarfile.open(fileobj=io.BytesIO(restored["files"])) as tar:
        cfg = json.load(tar.extractfile(CONFIG))
    user = cfg.get("db_user") or cfg["db_name"]
    require(user == dbname == cfg["db_name"] and re.fullmatch("[a-zA-Z0-9]+",cfg["db_password"]), "DB identity")
    sql(target, db, f"CREATE USER '{user}'@'%' IDENTIFIED BY '{cfg['db_password']}';"
                    f"GRANT ALL ON `{dbname}`.* TO '{user}'@'%';")
    queue = hosts["redis-queue"]
    target.call("stop", "-t", "180", queue, timeout=240)
    require(target.inspect("container", queue)["State"]["ExitCode"] == 0, "Unclean Redis stop")
    target.call("run","--rm","-i","--pull","never","--network","none","--platform","linux/amd64",
                "--user","redis","--cap-drop","ALL","--security-opt","no-new-privileges","--read-only",
                "--mount",f"type=volume,src={dst['project']}_redis-queue,dst=/data",
                "--entrypoint","sh",b01.REDIS,"-c","cat >/data/dump.rdb",
                payload=restored["rdb"])
    target.call("start",queue)


def drill(source, record, lock, qa=False):
    ids = b01.verify_inventory(source.ownership(record), record)
    cache = ids["redis-queue"]
    pending_probe(source, cache)
    target_path = source.directory/("restore-" + secrets.token_hex(5))
    target_path.mkdir(mode=0o700)
    target = b01.Docker(target_path)
    b01.certificate(target_path)
    dst = local.new_record(target, lock, target_path/"owner.json", "b01")
    result = dict(source=record["project"], target=dst["project"], image=lock["app_id"])
    print("Backup preparation", flush=True)
    database = ids["db"]
    # Empty before bootstrap. None while Compose may have only partly succeeded.
    expected_target = {}
    source_starts = None

    def target_stopped(previous=None):
        require(expected_target is not None, "Unconfirmed recovery inventory; automatic return blocked")
        if expected_target:
            return require_stopped(target, dst, expected_target, previous)
        require(not containers(target, dst), "Unexpected recovery containers before bootstrap")

    def stop_source(previous=None):
        # A stop request can time out after a partial shutdown. Inspect all
        # original IDs even on error and detect a restart between observations.
        try:
            local.stop(source, record)
        finally:
            starts = require_stopped(source, record, ids, previous)
            require_stopped(source, record, ids, starts)
        return starts

    dbname = "saures_test_" + record["token"][:12]
    try:
        pause = monotonic()
        source.call("stop", "-t", "180", *[ids[s] for s in ("frontend","backend","scheduler","websocket")],
                    timeout=240)
        for _ in range(45):
            if pending_probe(source, cache, draining=True):
                break
            sleep(2)
        else:
            raise ValueError("Queue or worker did not drain")
        source.call("stop", "-t", "180", ids["worker"], timeout=240)
        pending_probe(source, cache)
        op(source, record, lock, b01.CHECK)
        # No workers on either site. Back up exactly one harmless read-only job.
        probe = "restore-" + secrets.token_hex(10)
        job = b01.SITE + "||" + probe
        op(source, record, lock, f"""
import sys
sys.path.insert(0, "/opt/saures")
import ops
frappe = ops.connect()
try:
    assert frappe.conf.saures_b01 and frappe.local.site == "saures-test.localhost"
    frappe.enqueue("frappe.ping", queue="short", job_id={probe!r})
finally:
    frappe.destroy()
""")
        pending_probe(source, cache, job)
        snapshot = int(time())
        rdb = queue_snapshot(source, cache)
        pending_probe(source, cache, job)
        before = json.loads(op(source, record, lock, INVENTORY))
        print("Source inventory",json.dumps({k:v[0] for k,v in before.items()}),flush=True)
        files = op(source, record, lock, SNAPSHOT)
        data = database_dump(source, database, dbname)
        marker, cutoff, cut, replay, _ = marker_interval(source, database, dbname, data)
        parts = {"files": files, "rdb": rdb, "dump": gzip.compress(data), "binlog": gzip.compress(replay)}
        pending_probe(source, cache, job)
        phrase = b01_archive.write_parts(target_path, lock, parts, snapshot, cutoff)
        result["sizes"] = {name:len(block) for name, block in parts.items()}
        outage = monotonic()
        source.call("stop", "-t", "180", ids["db"], ids["redis-queue"], ids["redis-cache"], timeout=240)
        source_starts = require_stopped(source, record, ids)
        result["loss_window_s"] = round(outage-cut, 3)
        print("Source fenced. Restoring", flush=True)
        def read(key):
            return (target_path/(key+".sfrappe")).read_bytes()
        altered = bytearray(read("binlog"))
        altered[-1] ^= 1
        try:
            local.unseal(bytes(altered), phrase, dict(lock, part="binlog", archive=target_path.name, snapshot=snapshot, cutoff=cutoff))
        except local.Blocked:
            result["corrupt_rejected"] = True
        else:
            raise ValueError("Corruption accepted")
        del phrase
        restored, start_time, end_time = b01_archive.read_parts(target_path, lock)
        require((start_time, end_time) == (snapshot, cutoff), "Recovery interval changed")
        result.update(snapshot=snapshot, cutoff=cutoff)
        require(restored == parts, "Backup payload mismatch")
        print("Sealed backup round trip and corruption refusal OK", flush=True)
        require_stopped(source, record, ids, source_starts)
        expected_target = None
        local.bootstrap_db(target, dst, lock)
        hosts = containers(target, dst)
        require(hosts.keys() == b01.STORAGE.keys(), "Unexpected recovery storage")
        expected_target = hosts
        restore_storage(target, dst, lock, hosts, restored, dbname, marker)
        result["pitr_rows"] = [1, 2]
        print("PITR markers 1, 2 present and 3 excluded", flush=True)
        queue = hosts["redis-queue"]
        op(target, dst, lock, b01.CHECK)
        pending_probe(target, queue, job)
        after = json.loads(op(target, dst, lock, INVENTORY))
        require(after == before, "Restored inventory mismatch: " + ",".join(k for k in before if before[k]!=after.get(k)))
        result["matched"] = {k:v[0] for k,v in before.items()}
        require_stopped(source, record, ids, source_starts)
        require(containers(target, dst) == hosts, "Recovery storage changed before activation")
        expected_target = None
        target.compose(dst, lock, "up","-d","--no-build","--no-recreate","--pull","never","backend","websocket","frontend")
        live = containers(target, dst)
        require(hosts.items() <= live.items() and live.keys() == hosts.keys() | {"backend", "websocket", "frontend"},
                "Unexpected recovery services")
        expected_target = live
        for service in ("backend", "websocket", "frontend"):
            b01.verify_restrictions(target.inspect("container", live[service]))
        get_login(target_path, (source.directory/"admin").read_text())
        require_stopped(source, record, ids, source_starts)
        pending_probe(target, queue, job)
        result["restored_queue"] = {"method": "frappe.ping", "pending": 1, "consumers": 0}
        result["recovery_login_s"] = round(monotonic()-outage, 3)
        result["planned_unavailability_s"] = round(monotonic()-pause, 3)
        print(json.dumps(result), flush=True)
        if qa:
            admin = target_path/"admin"
            admin.write_bytes((source.directory/"admin").read_bytes())
            try:
                print("QA available",target_path.name,flush=True)
                for _ in range(300):
                    if (target_path/"qa-finished").exists():
                        break
                    sleep(2)
            finally:
                admin.unlink()
            require_stopped(source, record, ids, source_starts)
    finally:
        try:
            local.stop(target, dst)
            target_starts = target_stopped()
        finally:
            source_starts = stop_source(source_starts)
        # A closed Docker Desktop listener can still be in TIME_WAIT.
        # Keep the exclusive bind check, never reclaim a port from another process.
        for attempt in range(46):
            try:
                local.port_free(b01.PORT)
                break
            except local.Blocked:
                if attempt == 45:
                    raise
                sleep(2)
        print("Source port available after", attempt, "retries", flush=True)
        require_stopped(source, record, ids, source_starts)
        target_stopped(target_starts)
        try:
            require(b01.start(source, record, lock) == ids, "Source inventory changed during restart")
            target_stopped(target_starts)
        except BaseException:
            stop_source()
            raise
        print("Source services restarted", flush=True)
    # The restart check covers the first poll. Recheck before every retry
    # and on every exit, including Redis errors, timeout and interruption.
    for _ in range(45):
        try:
            state = source.call("exec", cache, "redis-cli", "--raw", "HGET", "rq:job:" + job, "status")
            if state == "finished":
                break
            sleep(2)
        finally:
            try:
                target_stopped(target_starts)
            except BaseException:
                stop_source()
                raise
    else:
        raise ValueError("Pending probe did not finish on the original site")
    print("Original queue drained the pending probe after target shutdown", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--qa", action="store_true", help="Keep the restored copy available for up to 10 min")
    mode.add_argument("--backup-only", action="store_true",
                      help="Pause B01 application writers once for a full backup; no restore or PITR")
    mode.add_argument("--archive-binlog", type=int, metavar="SNAPSHOT",
                      help="Read existing binlogs up to a committed position for a fresh full backup")
    args = parser.parse_args()
    require(re.fullmatch("sha256:[0-9a-f]{64}", args.image), "Exact image required")
    os.umask(0o077)
    with local.operation_lock():
        engine = BackupDocker if args.backup_only else b01.Docker
        d = engine(local.STATE/("b01-"+args.image[7:19]))
        r = local.read_json(d.directory/"owner.json")
        require(r["kind"] == "b01" and r["stage"] == "ready" and r["image_id"] == args.image, "Wrong B01")
        lock = {"app_id":args.image,"app_tag":args.image}
        if args.backup_only:
            print(json.dumps(backup_only(d, r, lock)))
        elif args.archive_binlog is not None:
            print(json.dumps(archive_binlog(d, r, lock, args.archive_binlog)))
        else:
            drill(d, r, lock, args.qa)
