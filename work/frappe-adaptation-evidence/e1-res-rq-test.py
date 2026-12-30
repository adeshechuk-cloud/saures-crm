"""Run the B01 RQ read-only probe on one disposable Redis, without a site or network."""
import json
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "SAURES-CRM-frappe/infra")]
import b01
import local

PROBE = runpy.run_path(str(HERE / "pre-stage11-recovery.py"))["RQ_PROBE"]
START = r"""
umask 077
test "$(id -un)" = redis
test "$(id -u)" != 0
grep -Eq '^CapEff:[[:space:]]+0+$' /proc/self/status
grep -Eq '^NoNewPrivs:[[:space:]]+1$' /proc/self/status
redis-server --daemonize yes --port 0 --unixsocket /data/queue.sock --unixsocketperm 700 \
    --dir /data --pidfile /data/redis.pid --logfile /data/redis.log --save "" --appendonly no
cli() { redis-cli --raw -s /data/queue.sock "$@"; }
for i in $(seq 1 100); do
    if test "$(cli PING 2>/dev/null)" = PONG; then break; fi
    sleep 0.1
done
test -S /data/queue.sock
cli INFO server | grep -q '^redis_version:7\.2\.'
exec redis-cli --raw -s /data/queue.sock
"""


def scenario():
    # One stdin session per fixture. Compare every reply, including the key transitions.
    origin = "home-frappe-frappe-bench:short"
    queue = "rq:queue:" + origin
    job = "saures-test.localhost||restore-0123456789abcdef0123"
    marker = "rq:job:" + job
    worker = "rq:worker:fixture"
    seed = "for i=1,512 do redis.call('SET','fixture:'..i,1) end return redis.call('SCAN',0,'COUNT',128)[1]"

    def probe(expected, pending=""):
        return expected, "EVAL_RO", PROBE, 0, pending

    return [
        (0, "DBSIZE"), probe("IDLE"),
        ("PAGED", "EVAL", seed + " ~= '0' and 'PAGED' or 'FAILED'", 0), (512, "DBSIZE"),
        (1, "SADD", "rq:queues", queue),
        (2, "HSET", worker, "state", "idle", "current_job", ""),
        (1, "HSET", "rq:job:old", "status", "finished"),
        (1, "ZADD", "rq:finished:short", 1, "old"), probe("IDLE"),
        (1, "RPUSH", queue, "other"), probe("BUSY"),
        ("other", "LMOVE", queue, queue+":intermediate", "LEFT", "RIGHT"), probe("BUSY"),
        (1, "DEL", queue+":intermediate"),
        (1, "ZADD", "rq:wip:"+origin, 1, "other:execution"), probe("BUSY"), (1, "DEL", "rq:wip:"+origin),
        (1, "HSET", "rq:execution:other:execution", "job_id", "other"), probe("BUSY"),
        (1, "DEL", "rq:execution:other:execution"),
        (1, "ZADD", "rq:executions:other", 1, "execution"), probe("BUSY"), (1, "DEL", "rq:executions:other"),
        (0, "HSET", worker, "state", "busy"), probe("BUSY"),
        (0, "HSET", worker, "state", "idle", "current_job", "other"), probe("BUSY"), (1, "DEL", worker),
        (1, "HSET", "rq:job:other", "status", "started"), probe("BUSY"),
        (0, "HSET", "rq:job:other", "status", "queued"), probe("BUSY"),
        (0, "HSET", "rq:job:other", "status", "failed"), probe("IDLE"),
        probe("MISSING", job), (2, "HSET", marker, "status", "queued", "origin", origin),
        (1, "RPUSH", queue, job), probe("PROBE", job),
        (2, "RPUSH", queue, job), probe("MISSING", job), (job, "RPOP", queue),
        (1, "RPUSH", "rq:queue:other", "other"), probe("BUSY", job), (1, "DEL", "rq:queue:other"),
        (1, "HSET", "rq:execution:running", "job_id", "other"), probe("BUSY", job),
        (1, "DEL", "rq:execution:running"),
        (0, "HSET", marker, "status", "started"), probe("MISSING", job),
        (0, "HSET", marker, "status", "queued"), probe("PROBE", job),
        (1, "EVAL", "for i=513,4097 do redis.call('SET','fixture:'..i,1) end return 1", 0),
        probe("LIMIT"),
    ]


def check():
    steps = scenario()
    stream = "".join(" ".join(map(json.dumps, args)) + "\n" for _, *args in steps).encode()
    engine = local.Docker()
    replies = engine.call("run", "--rm", "-i", "--network", "none", "--platform", "linux/amd64",
                          "--pull", "never", "--user", "redis", "--security-opt", "no-new-privileges:true",
                          "--cap-drop", "ALL", "--read-only", "--tmpfs", "/data:mode=1777,size=16m",
                          "--memory", "128m", "--pids-limit", "32", "--entrypoint", "sh",
                          b01.REDIS, "-eu", "-c", START, payload=stream, raw=True, timeout=300)
    lines = replies.splitlines(keepends=True)
    if len(lines) != len(steps):
        raise ValueError(f"Expected {len(steps)} Redis replies, received {len(lines)}")
    for i, ((expected, *args), line) in enumerate(zip(steps, lines), 1):
        if line != f"{expected}\n".encode():
            raise ValueError(f"Unexpected {args[0]} reply at step {i}")
    checks = sum(step[1] == "EVAL_RO" for step in steps)
    print(f"Redis 7.2 {b01.REDIS} / {checks} RQ checks passed / Unix socket, tmpfs, network none")


if __name__ == "__main__":
    check()
