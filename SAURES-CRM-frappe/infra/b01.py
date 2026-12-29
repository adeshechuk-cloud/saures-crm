"""Provision a separate synthetic B01 from a locally built image, never the desktop project."""
import argparse
import json
import os
import re
import secrets

import local

PORT = 18811
SITE = "saures-test.localhost"
# Local linux/amd64 manifests checked in e1-af77e5c/service-images.json.
# A different build needs its own scan, qualification and reviewed pins.
DB = "sha256:c76d5cb8a49e5c1dd9a440f01722cea3972f789d031a9ba94afaf99033e045e7"
REDIS = "sha256:d1a3d5eea0be70419c4fb7c1e4603e0bda2ade62203101da3fc26cda0c63ef09"
STORAGE = {"db": (DB, "mysql"), "redis-cache": (REDIS, "redis"), "redis-queue": (REDIS, "redis")}
SERVICES = ["backend", "websocket", "frontend", "worker", "scheduler"]


class Docker(local.Docker):
    def __init__(self, directory):
        super().__init__()
        self.directory = local.checked(directory)

    def compose(self, record, lock, *args, **kwargs):
        if record.get("kind") != "b01" or record.get("image_id") != lock["app_id"]:
            local.refuse("Not this B01")
        verify_storage(self.ownership(record), record)
        env = dict(local.safe_env(), SAURES_OWNER=record["token"], SAURES_SUBNET=record["subnet"],
                   SAURES_INGRESS_SUBNET=record["ingress_subnet"], SAURES_APP_IMAGE=lock["app_id"],
                   SAURES_DB_IMAGE=DB, SAURES_REDIS_IMAGE=REDIS, SAURES_SITE=SITE,
                   SAURES_PORT=str(PORT), B01_DIRECTORY=str(self.directory))
        return self.call("compose", "--project-directory", str(local.INFRA),
                         "--env-file", str(local.INFRA/"empty.env"), "-f", "compose.yaml",
                         "-f", "b01.yaml", "-p", record["project"], *args, env=env, **kwargs)


def certificate(directory):
    config = directory/"openssl.cnf"
    config.write_text("""[req]
distinguished_name=dn
prompt=no
x509_extensions=server
[dn]
CN=saures-test.localhost
[server]
subjectAltName=DNS:saures-test.localhost,IP:127.0.0.1
basicConstraints=critical,CA:false
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
""")
    local.run(["openssl", "req", "-newkey", "rsa:3072", "-nodes", "-x509", "-sha256",
               "-days", "30", "-config", str(config), "-keyout", str(directory/"server.key"),
               "-out", str(directory/"server.crt")])


def provision(d, lock):
    local.port_free(PORT)
    folder = d.directory
    folder.mkdir(mode=0o700, exist_ok=False)
    certificate(folder)
    password = secrets.token_urlsafe(32).encode()
    with (folder/"admin").open("xb") as f:
        f.write(password)
    record = local.new_record(d, lock, folder/"owner.json", "b01")
    try:
        print("Provisioning", record["project"], flush=True)
        local.bootstrap_db(d, record, lock)
        print("Database ready", flush=True)
        local.ops(d, record, lock, "init", password)
        print("Site ready", flush=True)
    except BaseException:
        # start() has not yet been reached. Preserve the partial site and its
        # provisioning marker, and stop only services verified by ownership().
        local.stop(d, record)
        local.stopped(d, record)
        raise
    return record


# Enable native RQ only inside this fresh synthetic project. The desktop and
# qualification site profiles still forbid schedulers and external transport.
SETUP = """
import sys
sys.path.insert(0, "/opt/saures")
import ops
ops.verify()
site = ops.site_config()
site.update(saures_b01=1, pause_scheduler=0, disable_scheduler=0, saures_telephony_network=0,
            host_name="https://127.0.0.1:18811")
ops.write_json(ops.SITE_DIR / 'site_config.json', site)
common = ops.SITES/"common_site_config.json"
import json
ops.write_json(common, dict(json.loads(common.read_text()), scheduler_tick_interval=60))
frappe = ops.connect()
from frappe.utils.scheduler import toggle_scheduler
toggle_scheduler(True)
frappe.db.commit()
frappe.destroy()
"""

CHECK = """
import sys
sys.path.insert(0, "/opt/saures")
import ops
ops.dbroot()
frappe = ops.connect()
ops.require_no_gateway(frappe)
from frappe.utils.scheduler import is_scheduler_inactive
expected = dict(ops.SAFETY, saures_b01=1, pause_scheduler=0, disable_scheduler=0,
                saures_telephony_network=0, saures_local_owner=ops.owner(), db_host="db",
                redis_queue="redis://redis-queue:6379", redis_cache="redis://redis-cache:6379")
if (frappe.local.site != "saures-test.localhost" or is_scheduler_inactive(False)
        or any(frappe.conf.get(k) != v for k, v in expected.items())
        or frappe.db.exists("Email Account", {"enable_incoming": 1})
        or frappe.db.exists("Email Account", {"enable_outgoing": 1})):
    raise RuntimeError("Not a closed B01 site")
frappe.destroy()
"""


def verify_restrictions(container, user="frappe"):
    host = container["HostConfig"]
    nnp = {"no-new-privileges", "no-new-privileges:true", "no-new-privileges=true"}
    if (container["Config"]["User"].split(":")[0] != user
            or host.get("Privileged") or host.get("CapAdd")
            or host.get("CapDrop") != ["ALL"]
            or not nnp.intersection(host.get("SecurityOpt") or [])):
        local.refuse("B01 service privileges changed")


def verify_storage(resources, record):
    # Check existing containers before Compose can start an older site with
    # --no-recreate. During bootstrap only a subset of services exists.
    found = {}
    for container in resources["container"]:
        name = container["Config"]["Labels"]["com.docker.compose.service"]
        if name in STORAGE:
            image, user = STORAGE[name]
            if (name in found or container["Image"] != image
                    or container["Config"].get("Entrypoint") != ["docker-entrypoint.sh"]):
                local.refuse("B01 storage image or entrypoint changed")
            verify_restrictions(container, user)
            found[name] = container["Id"]
    if record.get("stage") == "ready" and (found.keys() != STORAGE.keys()
                                           or record.get("storage_ids") != found):
        local.refuse("B01 storage containers missing or changed")
    return found


def verify_inventory(resources, record):
    verify_storage(resources, record)
    project = record["project"]
    required = set(SERVICES) | {"db", "redis-cache", "redis-queue"}
    instances = {}
    for container in resources["container"]:
        name = container["Config"]["Labels"]["com.docker.compose.service"]
        front = name == "frontend"
        networks = {project+"_local"} | ({project+"_ingress"} if front else set())
        ports = {"8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(PORT)}]} if front else {}
        if (name not in required or name in instances or not container["State"]["Running"]
                or (name in SERVICES and container["Image"] != record["image_id"])
                or (container["HostConfig"]["PortBindings"] or {}) != ports
                or set(container["NetworkSettings"]["Networks"]) != networks
                or (name in ("worker", "scheduler", "websocket") and not container["HostConfig"]["Init"])):
            local.refuse("B01 service mismatch")
        if name in SERVICES and record.get("restricted"):
            verify_restrictions(container)
        instances[name] = container["Id"]
    if set(instances) != required:
        local.refuse("Incomplete B01")
    return instances


def start(d, record, lock, *, fresh=False):
    if not fresh:
        local.stopped(d, record)
        local.port_free(PORT)
        local.db_start(d, record, lock)
    for script in ([SETUP, CHECK] if fresh else [CHECK]):
        d.compose(record, lock, "run", "--rm", "-T", "--no-deps", "--entrypoint",
                  "/home/frappe/frappe-bench/env/bin/python", "ops", "-",
                  payload=script.encode(), timeout=180)
    if fresh:
        record["storage_ids"] = verify_storage(d.ownership(record), record)
        if record["storage_ids"].keys() != STORAGE.keys():
            local.refuse("Incomplete B01 storage")
        record["restricted"] = True
        local.mark_ready(d.directory/"owner.json", record)
    d.compose(record, lock, "up", "-d", "--no-build", "--no-recreate", "--pull", "never", *SERVICES)
    return verify_inventory(d.ownership(record), record)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("create", "start", "status", "stop"))
    parser.add_argument("--image", required=True, help="Exact sha256:... from gates/build.py")
    args = parser.parse_args()
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", args.image):
        parser.error("An immutable Docker image ID is required")
    os.umask(0o077)
    with local.operation_lock():
        d = Docker(local.STATE/("b01-" + args.image[7:19]))
        lock = {"app_id": args.image}
        if args.action == "create":
            for ref in (args.image, DB, REDIS):
                d.image(ref)
            record = provision(d, lock)
        else:
            record = local.read_json(d.directory/"owner.json")
            if record["kind"] != "b01" or record["image_id"] != args.image:
                local.refuse("Foreign project")
            if args.action == "stop":
                local.stop(d, record)
                return
            if record["stage"] != "ready":
                local.refuse("Incomplete B01")
        if args.action == "status":
            instances = verify_inventory(d.ownership(record), record)
        else:
            try:
                instances = start(d, record, lock, fresh=args.action == "create")
            except BaseException:
                local.stop(d, record)
                raise
        print(json.dumps(dict(project=record["project"], image=args.image, containers=instances)))


if __name__ == "__main__":
    main()
