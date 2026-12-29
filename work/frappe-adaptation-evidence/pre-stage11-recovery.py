"""Offline rehearsal for synthetic B01 only. Run from SAURES-CRM-frappe, after QA."""
import argparse
import gzip
import json
import os
from pathlib import Path
import re
import secrets
import sys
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


def sql(engine, database, script, query=SQL):
    return engine.call("exec", "-i", database, "bash", "-c", DB_AUTH+query,
                       payload=script if isinstance(script, bytes) else script.encode(), raw=True, timeout=240)


def op(engine, record, lock, script, payload=None):
    return engine.compose(record, lock, "run", "--rm", "-T", "--no-deps",
                          "--entrypoint", PYTHON, "ops", "-c", script,
                          payload=payload, raw=True, timeout=480)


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


def pending_probe(engine, redis, job):
    def cli(*args):
        return engine.call("exec", redis, "redis-cli", "--raw", *args)
    queue = cli("HGET", "rq:job:" + job, "origin")
    require(queue and cli("HGET", "rq:job:" + job, "status") == "queued", "Missing pending job")
    require(cli("LRANGE", "rq:queue:" + queue, "0", "-1") == job, "Unexpected pending queue")


def queue_snapshot(source, cache):
    # A previous dump.rdb can still exist after a Redis error reply.
    require(source.call("exec", cache, "redis-cli", "--raw", "SAVE") == "OK",
            "Redis snapshot not confirmed")
    rdb = source.call("exec", cache, "cat", "/data/dump.rdb", raw=True)
    require(rdb.startswith(b"REDIS"), "Missing queue data")
    return rdb


def get_login(directory, admin):
    # The macOS Python 3.9 LibreSSL does not accept this exact leaf as a trust
    # anchor. Use curl's local trust file and prohibit proxies and redirects.
    query = ["/usr/bin/curl","-q","--silent","--show-error","--fail","--noproxy","*",
             "--max-time","90","--cacert",str(directory/"server.crt")]
    for attempt in range(16):
        try:
            if json.loads(local.run(query+["https://127.0.0.1:18811/api/method/ping"])) == {"message":"pong"}:
                break
        except local.Blocked:
            pass
        sleep(2)
    else:
        raise ValueError("HTTPS not ready")
    body = urllib.parse.urlencode(dict(usr="Administrator", pwd=admin))
    reply = local.run(query+["--data-binary","@-","https://127.0.0.1:18811/api/method/login"],payload=body.encode())
    require(json.loads(reply).get("message") == "Logged In", "Login")


def drill(source, record, lock, qa=False):
    target_path = source.directory/("restore-" + secrets.token_hex(5))
    target_path.mkdir(mode=0o700)
    target = b01.Docker(target_path)
    b01.certificate(target_path)
    dst = local.new_record(target, lock, target_path/"owner.json", "b01")
    ids = b01.verify_inventory(source.ownership(record), record)
    result = dict(source=record["project"], target=dst["project"], image=lock["app_id"])
    print("Backup preparation", flush=True)
    database = ids["db"]
    cache = ids["redis-queue"]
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
            if not source.call("exec",cache,"redis-cli","--scan","--pattern","rq:queue:*"):
                break
            sleep(2)
        source.call("stop", "-t", "180", ids["worker"], timeout=240)
        require(not source.call("exec", cache, "redis-cli", "--scan", "--pattern", "rq:queue:*"),
                "Queue must be drained before recovery")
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
        before = json.loads(op(source, record, lock, INVENTORY))
        print("Source inventory",json.dumps({k:v[0] for k,v in before.items()}),flush=True)
        files = op(source, record, lock, SNAPSHOT)
        data = sql(source, database, b"", 'mariadb-dump --defaults-extra-file="$cnf" '
                   '--single-transaction --master-data=2 --hex-blob --databases '+dbname)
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
        parts = {"files": files, "rdb": rdb, "dump": gzip.compress(data), "binlog": gzip.compress(replay)}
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
        db = hosts["db"]
        sql(target, db, gzip.decompress(restored["dump"]))
        sql(target, db, gzip.decompress(restored["binlog"]))
        require(sql(target, db, f"USE {dbname}; SELECT id FROM {marker} ORDER BY id;") == b"1\n2\n", "PITR marker")
        result["pitr_rows"] = [1, 2]
        print("PITR markers 1, 2 present and 3 excluded", flush=True)
        op(target, dst, lock, RESTORE, restored["files"])
        import io, tarfile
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
                    "--mount",f"type=volume,src={dst['project']}_redis-queue,dst=/data",
                    "--entrypoint","sh",b01.REDIS,"-c","cat >/data/dump.rdb && chown redis:redis /data/dump.rdb",
                    payload=restored["rdb"])
        target.call("start",queue)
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
    parser.add_argument("--qa", action="store_true", help="Keep the restored copy available for up to 10 min")
    args = parser.parse_args()
    require(re.fullmatch("sha256:[0-9a-f]{64}", args.image), "Exact image required")
    os.umask(0o077)
    with local.operation_lock():
        d = b01.Docker(local.STATE/("b01-"+args.image[7:19]))
        r = local.read_json(d.directory/"owner.json")
        require(r["kind"] == "b01" and r["stage"] == "ready" and r["image_id"] == args.image, "Wrong B01")
        drill(d,r,{"app_id":args.image,"app_tag":args.image}, args.qa)
