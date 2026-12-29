"""Check storage identity on a synthetic B01 or its fenced recovery copy, without exposing secrets."""
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path("infra").resolve()))
import b01
import local

def inspect_storage(image, generation=None):
    if not __debug__ or not re.fullmatch("sha256:[0-9a-f]{64}", image):
        raise ValueError("Exact B01 image required")
    folder = local.STATE/("b01-"+image[7:19])
    parent = local.read_json(folder/"owner.json")
    assert parent["kind"] == "b01" and parent["stage"] == "ready" and parent["image_id"] == image
    if generation:
        assert re.fullmatch("restore-[0-9a-f]{10}", generation)
        local.stopped(b01.Docker(folder), parent)
        folder = folder/generation
    engine = b01.Docker(folder)
    owner = local.read_json(folder/"owner.json")
    assert owner["image_id"] == image and owner["kind"] == "b01"
    resources = engine.ownership(owner)
    ids = b01.verify_storage(resources, owner)
    assert ids.keys() == b01.STORAGE.keys()
    live = {c["Config"]["Labels"]["com.docker.compose.service"]:c for c in resources["container"]}
    if generation:
        assert owner["project"] != parent["project"] and not set(ids.values()) & set(parent["storage_ids"].values())
        assert live.keys() == {"db", "redis-cache", "redis-queue", "frontend", "websocket", "backend"}
    else:
        b01.verify_inventory(resources, owner)
    result = {}
    for name, ident in ids.items():
        c = live[name]
        db = name == "db"
        assert c["State"]["Running"] and not c["HostConfig"]["PortBindings"]
        assert set(c["NetworkSettings"]["Networks"]) == {owner["project"]+"_local"}
        fields = engine.call("exec", ident, "sh", "-ec",
            "grep -E '^(Name|Uid|CapEff|CapBnd|NoNewPrivs|Seccomp):' /proc/1/status").splitlines()
        flags = {k:v.strip() for k,v in (s.split(":",1) for s in fields)}
        assert flags["Name"] == ("mariadbd" if db else "redis-server")
        assert flags["Uid"].split() == ["999"]*4 and flags["NoNewPrivs"] == "1" and flags["Seccomp"] == "2"
        assert flags["CapEff"] == flags["CapBnd"] == "0"*16
        mounts = {m["Destination"]:m for m in c["Mounts"]}
        data = mounts["/var/lib/mysql" if db else "/data"]
        assert data["Type"] == "volume" and data["RW"]
        if db or name == "redis-queue":
            assert data["Name"] == owner["project"]+("_db-data" if db else "_redis-queue")
        if db:
            secret = mounts["/run/saures-secret"]
            assert secret["Name"] == owner["project"]+"_db-secret" and not secret["RW"]
            engine.call("exec", ident, "sh", "-ec",
                        "test -r /run/saures-secret/db-root && ! command -v gosu && healthcheck.sh --connect --innodb_initialized")
        else:
            assert engine.call("exec", ident, "redis-cli", "ping") == "PONG"
        result[name] = dict(id=ident, image=c["Image"], user=c["Config"]["User"], pid1=flags,
                            entrypoint=c["Config"]["Entrypoint"], data=data["Name"], healthy=True)
    return dict(project=owner["project"], image=image, storage=result)

if __name__ == "__main__":
    print(json.dumps(inspect_storage(*sys.argv[1:]), indent=2, sort_keys=True))
