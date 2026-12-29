"""Run from SAURES-CRM-frappe. Only the archived B01 ping, with no general worker."""
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path("infra").resolve()))
import b01
import b01_archive
import local


# The disposable app joins only the disposable Redis loopback. Never unpickle a job,
# call a function from its metadata or run a callback from a restored queue.
PROBE = r"""
import json, pickle, re, sys, zlib
import frappe, redis, rq
from rq.job import JobStatus
from rq.serializers import JSONSerializer

if not __debug__:
    raise RuntimeError("Enable assertions")
r = redis.Redis(socket_timeout=5)
queue = rq.Queue("home-frappe-frappe-bench:short", connection=r)
marker = "saures:res02:completed"
expected = pickle.dumps(("frappe.utils.background_jobs.execute_job", None, (),
    dict(site="saures-test.localhost", user="Administrator", method="frappe.ping",
         event=None, job_name="frappe.ping", is_async=True, kwargs={})), protocol=5)


def allowed(data):
    stream = zlib.decompressobj()
    return (stream.decompress(data, len(expected)+1) == expected
            and stream.eof and not stream.unused_data)


def take():
    return rq.Queue.dequeue_any([queue], None, connection=r, serializer=JSONSerializer)


def check():
    assert list(r.scan_iter("rq:queue:*")) == [queue.key.encode()]
    job_id, = r.lrange(queue.key, 0, -1)
    assert re.fullmatch(rb"saures-test\.localhost\|\|restore-[a-f0-9]{20}", job_id)
    status, origin, data = r.hmget(b"rq:job:"+job_id, "status", "origin", "data")
    assert status == b"queued" and origin == queue.name.encode()
    assert len(data) < 4096 and allowed(data)
    assert not allowed(data+b"x")
    assert not allowed(zlib.compress(expected.replace(b"frappe.ping", b"frappe.pong")))
    assert not allowed(zlib.compress(expected.replace(b"saures-test", b"other-site0")))
    return job_id


server = r.info("server")
result = dict(redis=server["redis_version"], run=server["run_id"], rq=rq.__version__)
if sys.argv[1] == "first":
    assert not r.exists(marker)
    job_id = check()
    r.rpush(queue.key, job_id)
    try:
        check()
    except ValueError:
        assert r.rpop(queue.key) == job_id
    else:
        raise RuntimeError("Accepted duplicate")
    assert check() == job_id
    job, _ = take()
    assert job.id.encode() == job_id and job.get_status() == JobStatus.QUEUED
    assert r.lrange(queue.intermediate_queue.key, 0, -1) == [job_id]
    assert frappe.ping() == "pong"
    with r.pipeline(transaction=True) as tx:
        job.set_status(JobStatus.FINISHED, pipeline=tx)
        tx.lrem(queue.intermediate_queue.key, 1, job_id)
        tx.set(marker, job_id, nx=True)
        assert tx.execute()[1:] == [1, True]
    assert r.save()
    result.update(calls=1, response="pong", rejected=["trailing_data","method","site","duplicate"])
else:
    assert sys.argv[1] == "restart"
    result.update(calls=0)
assert r.llen(queue.key) == r.llen(queue.intermediate_queue.key) == 0
assert take() is None
assert r.hget(b"rq:job:"+r.get(marker), "status") == b"finished"
result.update(pending=0, intermediate=0, status="finished")
print(json.dumps(result))
"""

START = """
redis-server --dir /data --bind 127.0.0.1 --daemonize yes --save "" --pidfile /tmp/r.pid --logfile /tmp/r.log
for n in $(seq 1 100); do
    if [ "$(redis-cli --raw ping 2>/dev/null)" = PONG ]; then exit 0; fi
    sleep 0.05
done
exit 1
"""


def drill(image, snapshot):
    if not __debug__ or not re.fullmatch("sha256:[a-f0-9]{64}", image):
        raise ValueError("Exact image required")
    folder = local.checked(local.STATE / ("b01-" + image[7:19]))
    owner = local.read_json(folder / "owner.json")
    assert owner["kind"] == "b01" and owner["stage"] == "ready" and owner["image_id"] == image
    source, = [p for p in folder.glob("restore-*") if (p / "capture.bin").is_file()
               and b01_archive.capture_lock(p, {})["snapshot"] == snapshot]
    path = local.checked(source / "rdb.sfrappe")
    before = local.digest(path)
    parts, start, cutoff = b01_archive.read_parts(source, dict(app_id=image, app_tag=image))
    assert start == snapshot and parts["rdb"].startswith(b"REDIS")
    engine = local.Docker()
    common = ("run", "--rm", "--platform", "linux/amd64", "--pull", "never", "--read-only",
              "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--pids-limit", "64",
              "--memory", "256m", "--tmpfs", "/tmp:mode=1777,size=32m")
    cid = engine.call(*common, "-d", "--network", "none", "--user", "redis",
                      "--tmpfs", "/data:uid=999,gid=999,mode=0700,size=16m",
                      "--entrypoint", "sleep", b01.REDIS, "300")
    assert re.fullmatch("[a-f0-9]{64}", cid)
    try:
        instance = engine.inspect("container", cid)
        assert instance["Image"] == b01.REDIS and instance["HostConfig"]["NetworkMode"] == "none"
        assert not instance["HostConfig"]["PortBindings"] and not instance["Mounts"]
        engine.call("exec", "-i", cid, "sh", "-ec", "cat >/data/dump.rdb", payload=parts["rdb"])
        runs = {}
        for phase in ("first", "restart"):
            if phase == "restart":
                engine.call("exec", cid, "redis-cli", "shutdown", "nosave")
            engine.call("exec", cid, "sh", "-ec", START)
            runs[phase] = json.loads(engine.call(*common, "-i", "--network", "container:" + cid,
                "--user", "frappe", "--entrypoint", "/home/frappe/frappe-bench/env/bin/python",
                image, "-B", "-", phase, payload=PROBE.encode()))
        assert runs["first"].pop("run") != runs["restart"].pop("run")
    finally:
        engine.call("rm", "-f", cid)
    assert local.digest(path) == before
    return dict(image=image, redis_image=b01.REDIS, snapshot=start, cutoff=cutoff,
                method="frappe.ping", redis_restarted=True, original_rdb_unchanged=True,
                network="none", temporary_redis_removed=True, **runs)


if __name__ == "__main__":
    os.umask(0o077)
    image, snapshot = sys.argv[1:]
    print(json.dumps(drill(image, int(snapshot)), indent=2))
