"""Exercise the B01 snapshot guard against a stale dump on a disposable Redis tmpfs."""
import json
from pathlib import Path
import re
import runpy
import sys
from unittest.mock import patch

if not __debug__:
    raise SystemExit("Assertions required")

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "SAURES-CRM-frappe/infra")]
import b01
import local


def check():
    snapshot = runpy.run_path(str(HERE / "pre-stage11-recovery.py"))["queue_snapshot"]
    start = runpy.run_path(str(HERE / "e1-res-queue.py"))["START"]
    engine = local.Docker()
    cid = engine.call("run", "--rm", "-d", "--pull", "never", "--network", "none",
                      "--platform", "linux/amd64", "--user", "redis", "--read-only",
                      "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                      "--memory", "128m", "--pids-limit", "32",
                      "--tmpfs", "/tmp:mode=1777,size=8m", "--tmpfs", "/data:uid=999,gid=999,mode=0700,size=8m",
                      "--entrypoint", "sleep", b01.REDIS, "240")
    assert re.fullmatch("[a-f0-9]{64}", cid)
    try:
        info = engine.inspect("container", cid)
        assert info["Image"] == b01.REDIS and info["HostConfig"]["NetworkMode"] == "none"
        assert not info["Mounts"] and not info["HostConfig"]["PortBindings"]
        engine.call("exec", cid, "sh", "-ec", start)
        assert engine.call("exec", cid, "redis-cli", "SET", "marker", "first") == "OK"
        original = snapshot(engine, cid)
        assert engine.call("exec", cid, "redis-cli", "SET", "marker", "second") == "OK"
        engine.call("exec", cid, "chmod", "0500", "/data")
        with patch.object(engine, "call", wraps=engine.call) as calls:
            try:
                snapshot(engine, cid)
            except ValueError as exc:
                assert str(exc) == "Redis snapshot not confirmed"
            else:
                raise AssertionError("Stale RDB accepted")
            calls.assert_called_once_with("exec", cid, "redis-cli", "--raw", "SAVE")
        assert engine.call("exec", cid, "cat", "/data/dump.rdb", raw=True) == original
        engine.call("exec", cid, "chmod", "0700", "/data")
        assert snapshot(engine, cid) != original
        assert engine.call("exec", cid, "redis-cli", "SET", "marker", "unsaved") == "OK"
        engine.call("exec", cid, "redis-cli", "SHUTDOWN", "NOSAVE")
        engine.call("exec", cid, "sh", "-ec", start)
        assert engine.call("exec", cid, "redis-cli", "GET", "marker") == "second"
    finally:
        engine.call("stop", "-t", "2", cid)
    return dict(image=b01.REDIS, network="none", storage="tmpfs",
                stale_dump_present=True, read_after_error=False, fresh_save_after_recovery=True,
                reloaded_after_nosave="second")


if __name__ == "__main__":
    print(json.dumps(check(), indent=2))
