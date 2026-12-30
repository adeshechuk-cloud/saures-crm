"""Two fresh, sequential sites. No active B01, frontend, scheduler or general worker."""
import argparse
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import runpy
import secrets
import shutil
import signal
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1] / "SAURES-CRM-frappe/infra"), str(HERE)]
import b01
import local

IMAGE = "sha256:b6b8bb5a7e18b15b03c0cbd70a059b0784feca059ff5d2bffae708411e537e7c"
TEST_SHA = "f8230f20a3c4d2b8ac2e94fec6662e3bf919a8fe054f7bd6d6499aba583a49cd"
LOCK = dict(app_id=IMAGE, app_tag=IMAGE)
IMAGES = {"ops": IMAGE, "secret-init": IMAGE, **{s: v[0] for s, v in b01.STORAGE.items()}}
BENCH = "/home/frappe/frappe-bench"
SITE = {"sites": BENCH + "/sites", "logs": BENCH + "/logs", "db-secret": "/run/saures-secret"}
MOUNTS = {"ops": SITE, "secret-init": SITE, "db": {"db-data": "/var/lib/mysql", "db-secret": SITE["db-secret"]},
          "redis-cache": {"redis-cache": "/data"}, "redis-queue": {"redis-queue": "/data"}}
VOLUMES = set().union(*MOUNTS.values())
SERVICE = "com.docker.compose.service"


def require(condition, reason):
    if not condition:
        local.refuse(reason)


def project(config, record):
    """Reduce the pinned B01 compose model before any create. Cover every image VOLUME."""
    name = record["project"]
    labels = {local.LABEL: record["token"]}
    services = {}
    for service, image in IMAGES.items():
        original = config["services"][service]
        require(original["image"] == image and original["pull_policy"] == "never"
                and set(original["networks"]) == {"local"} and original["labels"] == labels,
                "Unexpected Compose model")
        spec = {k: original[k] for k in ("image", "pull_policy", "platform", "restart", "labels", "entrypoint",
                "command", "environment", "user", "healthcheck", "cap_drop", "security_opt") if k in original}
        spec["networks"] = ["local"]
        spec["volumes"] = [dict(type="volume", source=v, target=path,
                                read_only=v == "db-secret" and service != "secret-init")
                           for v, path in MOUNTS[service].items()]
        services[service] = spec
    net = dict(driver="bridge", internal=True, labels=labels, ipam={"config": [{"subnet": record["subnet"]}]})
    return dict(name=name, services=services, networks={"local": net},
                volumes={key: dict(driver="local", labels=labels) for key in sorted(VOLUMES)})


class Trial(b01.Docker):
    def __init__(self, folder):
        super().__init__(folder)
        self.known = set()

    def prepare(self, record):
        for service, image in IMAGES.items():
            meta = self.image(image)
            require(meta["Id"] == image and meta["Os"] == "linux" and meta["Architecture"] == "amd64"
                    and set(meta["Config"].get("Volumes") or {}) <= set(MOUNTS[service].values()),
                    "Unexpected local image or anonymous volume")
        model = super().compose(record, LOCK, "--profile", "ops", "config", "--format", "json")
        self.file = self.directory / "isolated.json"
        local.save_new(self.file, project(json.loads(model), record))
        self.digest = local.digest(self.file)

    @staticmethod
    def identity(kind, obj):
        return (kind, obj["Name"], obj["CreatedAt"]) if kind == "volume" else (kind, obj["Id"])

    def inventory(self, record, *, active=False):
        found = self.ownership(record)
        prefix = record["project"] + "_"
        seen = {self.identity(kind, obj) for kind, items in found.items() for obj in items}
        require(self.known <= seen, "Confirmed resource missing or replaced")
        for vol in found["volume"]:
            role = vol["Labels"]["com.docker.compose.volume"]
            require(role in VOLUMES and vol["Name"] == prefix + role and vol["Driver"] == "local"
                    and isinstance(vol["CreatedAt"], str) and vol["CreatedAt"]
                    and not vol.get("Options"), "Unexpected volume")
        for net in found["network"]:
            require(net["Name"] == prefix + "local" and net["Internal"] is True and net["Driver"] == "bridge"
                    and re.fullmatch("[a-f0-9]{64}", net["Id"]), "Unexpected network")
        for item in found["container"]:
            service = item["Config"]["Labels"][SERVICE]
            host = item["HostConfig"]
            require(item["Image"] == IMAGES[service] and re.fullmatch("[a-f0-9]{64}", item["Id"])
                    and not host.get("Privileged") and not host.get("PortBindings") and not host.get("PublishAllPorts")
                    and set(item["NetworkSettings"]["Networks"]) <= {prefix + "local"}, "Unexpected service")
            for mount in item["Mounts"]:
                require(mount["Type"] == "volume" and mount["Name"].startswith(prefix)
                        and MOUNTS[service][mount["Name"][len(prefix):]] == mount["Destination"], "Unexpected mount")
        if active:
            require(len(found["volume"]) == len(VOLUMES) and len(found["network"]) == 1
                    and {v["Name"] for v in found["volume"]} == {prefix + v for v in VOLUMES}
                    and len(found["container"]) == len(b01.STORAGE)
                    and b01.verify_storage(found, record) == record["storage_ids"]
                    and record["storage_ids"].keys() == b01.STORAGE.keys(), "Incomplete isolated storage")
            for item in found["container"]:
                service = item["Config"]["Labels"][SERVICE]
                networks = item["NetworkSettings"]["Networks"]
                mounts = {(v["Name"], v["Destination"], v["RW"]) for v in item["Mounts"]}
                state = item["State"]
                require(state["Running"] is True and state["Paused"] is False and state["Restarting"] is False
                        and state["Status"] == "running" and len(item["Mounts"]) == len(MOUNTS[service])
                        and all(type(v["RW"]) is bool for v in item["Mounts"])
                        and set(networks) == {prefix + "local"}
                        and networks[prefix + "local"]["NetworkID"] == found["network"][0]["Id"]
                        and mounts == {(prefix + v, path, v != "db-secret") for v, path in MOUNTS[service].items()},
                        "Changed active storage or network")
        self.known = seen
        return found

    def compose(self, record, lock, *args, **kwargs):
        require(record["kind"] == "b01" and record["image_id"] == IMAGE and lock == LOCK
                and local.digest(local.checked(self.file)) == self.digest, "Changed trial")
        b01.verify_storage(self.inventory(record, active="storage_ids" in record), record)
        return self.call("compose", "--project-directory", str(local.INFRA), "--env-file", str(local.INFRA/"empty.env"),
                         "-f", str(self.file), "-p", record["project"], *args, **kwargs)

    def cleanup(self, record):
        # Local.stop also rechecks ownership on each pass. Never down, prune or force.
        self.inventory(record)
        local.stop(self, record)
        local.stopped(self, record)
        for kind in ("container", "network", "volume"):
            for obj in self.inventory(record)[kind]:
                key = obj["Name"] if kind == "volume" else obj["Id"]
                current = self.inspect(kind, key)
                label = current["Config"]["Labels"] if kind == "container" else current["Labels"]
                require(label[local.LABEL] == record["token"] and label["com.docker.compose.project"] == record["project"]
                        and self.identity(kind, current) == self.identity(kind, obj),
                        "Resource changed before cleanup")
                self.call(kind, "rm", key)
                self.known.remove(self.identity(kind, obj))
        require(not self.known, "Cleanup incomplete")
        self.ownership(record, fresh=True)


@contextmanager
def fresh(phase):
    require(shutil.disk_usage(local.STATE).free >= 3 * 1024**3, "Less than 3 GiB free")
    folder = local.checked(local.STATE / ("client-trial-" + secrets.token_hex(10)))
    d = Trial(folder)
    folder.mkdir(mode=0o700)
    try:
        record = local.new_record(d, LOCK, folder/"owner.json", "b01")
    except BaseException:
        if not any(folder.iterdir()):
            folder.rmdir()
        raise
    try:
        print(phase, record["project"], file=sys.stderr, flush=True)
        d.prepare(record)
        print(phase, "bootstrap", file=sys.stderr, flush=True)
        local.bootstrap_db(d, record, LOCK)
        record["storage_ids"] = b01.verify_storage(d.inventory(record), record)
        d.inventory(record, active=True)
        yield d, record
    finally:
        # Preserve the private owner marker on any unconfirmed teardown.
        d.cleanup(record)
        (folder/"isolated.json").unlink(missing_ok=True)
        (folder/"owner.json").unlink()
        folder.rmdir()
        print(phase, "removed", file=sys.stderr, flush=True)


MARKERS = """
import sys
sys.path.insert(0, "/opt/saures")
import ops
ops.verify_marker()
frappe = ops.connect()
try:
    if create:
        frappe.db.set_value("User", "Administrator", "middle_name", marker)
        frappe.db.commit()
    assert frappe.db.get_value("User", "Administrator", "middle_name") == marker
    for group in ("public", "private"):
        path = ops.SITE_DIR / group / "files" / (marker + ".txt")
        content = (group + marker).encode()
        if create:
            path.parent.mkdir(parents=True, exist_ok=True)
            ops.write_new(path, content)
        assert not path.is_symlink() and path.read_bytes() == content
finally:
    frappe.destroy()
print("verified")
"""


def op(d, record, script):
    return d.compose(record, LOCK, "run", "--rm", "-T", "--no-deps", "--entrypoint", BENCH + "/env/bin/python",
                     "ops", "-B", "-", "first", payload=("if not __debug__: raise RuntimeError()\n" + script).encode(),
                     timeout=180)


def site(d, record, marker, data=None):
    create = data is None
    print("init" if create else "restore", file=sys.stderr, flush=True)
    local.ops(d, record, LOCK, "init" if create else "restore", secrets.token_urlsafe(32).encode() if create else data)
    print("verify and check markers", file=sys.stderr, flush=True)
    local.ops(d, record, LOCK, "verify")
    require(op(d, record, f"marker={marker!r}\ncreate={create!r}\n" + MARKERS).splitlines()[-1] == "verified",
            "Synthetic data mismatch")
    local.mark_ready(d.directory/"owner.json", record)


def queue(d, record):
    # The same allowlisted ping as the recovery test, here on this site's new Redis only.
    probe = runpy.run_path(str(HERE / "e1-res-queue.py"))["PROBE"]
    require(probe.count("redis.Redis(socket_timeout=5)") == 1, "Review queue probe")
    probe = probe.replace("redis.Redis(socket_timeout=5)", "redis.Redis(host='redis-queue', socket_timeout=5)")
    pending = runpy.run_path(str(HERE / "pre-stage11-recovery.py"))["pending_probe"]
    cid = b01.verify_storage(d.inventory(record, active=True), record)["redis-queue"]
    pending(d, cid)
    job = "restore-" + secrets.token_hex(10)
    op(d, record, f"""
import sys
sys.path.insert(0, "/opt/saures")
import ops
ops.verify_marker()
frappe = ops.connect()
try:
    frappe.enqueue("frappe.ping", queue="short", job_id={job!r})
finally:
    frappe.destroy()
""")
    pending(d, cid, b01.SITE + "||" + job)
    result = json.loads(op(d, record, probe))
    pending(d, cid)
    require(result["calls"] == 1 and result["response"] == "pong" and result["status"] == "finished"
            and result["pending"] == result["intermediate"] == 0, "Queue check failed")
    return "restored_site_fresh_queue_ping_once"


def trial(test, with_queue):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    require(__debug__ and AESGCM and not test.is_symlink() and local.digest(test) == TEST_SHA, "Unexpected image test")
    for name, digest in (("compose.yaml", "46018f319053875ac821c990deaad1fa859f404098d1b9701143457cd13cd20a"),
                         ("b01.yaml", "bc80be0509dbc8377f792013f6d90439654bd5d5c250fedf24b2e9637f65c356")):
        require(local.digest(local.checked(local.INFRA / name)) == digest, "Review changed Compose sources")
    marker = "Trial" + secrets.token_hex(10)
    phrase = secrets.token_urlsafe(40)
    with local.operation_lock():
        with fresh("source") as (d, src):
            site(d, src, marker)
            print("backup", file=sys.stderr, flush=True)
            backup = local.ops(d, src, LOCK, "backup", raw=True)
            sealed = local.seal(backup, phrase, LOCK)
        data = local.unseal(sealed, phrase, LOCK)
        require(data == backup, "Archive mismatch")
        with fresh("target") as (d, dst):
            require(all(src[key] != dst[key] for key in ("project", "token")), "Reused source")
            site(d, dst, marker, data)
            print("restore verified", file=sys.stderr, flush=True)
            ping = queue(d, dst) if with_queue else "not_requested"
    return dict(workspace_base="4fd3321f3683a998789c1628eb8aa977888787b4", scope="two_disposable_sites",
                image=IMAGE, image_test_sha256=TEST_SHA, db=b01.DB, redis=b01.REDIS, archive_bytes=len(sealed),
                sealed_sha256=sha256(sealed).hexdigest(), restored=["database", "public", "private"], queue=ping,
                network="internal", published_ports=[], cleanup=True, installed_b01_verified=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image_test", type=Path)
    parser.add_argument("--queue", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        result = trial(args.image_test.absolute(), args.queue)
    except (Exception, KeyboardInterrupt) as error:
        raise SystemExit("Trial blocked: " + (str(error) if isinstance(error, local.Blocked)
                                              else type(error).__name__)) from None
    print(json.dumps(result, sort_keys=True))
