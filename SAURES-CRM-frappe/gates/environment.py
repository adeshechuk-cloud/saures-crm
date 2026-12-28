"""Check the Compose declarations with synthetic substitutions. Never start a service."""
import argparse
import json
import os
import subprocess
import tempfile

from check import PROFILE, checkout, digest, require

COMPOSE = PROFILE / "infra/compose.yaml"
PROFILES = {"test": ("saures-test.localhost", 18800), "qualification": ("saures-qualification.localhost", 18810)}
TARGETS = {"sites": "/home/frappe/frappe-bench/sites", "logs": "/home/frappe/frappe-bench/logs",
           "db-data": "/var/lib/mysql", "db-secret": "/run/saures-secret", "redis-queue": "/data"}
MOUNTS = {
    "db": {"db-data", "db-secret"}, "redis-cache": set(), "redis-queue": {"redis-queue"},
    "secret-init": {"db-secret"}, "ops": {"sites", "logs", "db-secret"},
    **{name: {"sites", "logs"} for name in ("backend", "websocket", "frontend", "reminders")},
}


def render(profile):
    site, port = PROFILES[profile]
    with tempfile.TemporaryDirectory() as folder:
        env = dict(PATH=os.environ["PATH"], HOME=os.environ["HOME"],
                   DOCKER_HOST="unix://" + folder + "/absent.sock", COMPOSE_DISABLE_ENV_FILE="1",
                   SAURES_APP_IMAGE="offline:app", SAURES_DB_IMAGE="offline:db",
                   SAURES_REDIS_IMAGE="offline:redis", SAURES_OWNER="offline",
                   SAURES_SUBNET="192.0.2.0/26", SAURES_INGRESS_SUBNET="192.0.2.64/26")
        if profile == "qualification":
            env.update(SAURES_SITE=site, SAURES_PORT=str(port))
        cmd = ["docker", "compose", "--env-file", os.devnull, "-f", "-", "-p", "e0" + profile,
               "--profile", "ops", "config", "--format", "json"]
        result = subprocess.run(cmd, input=COMPOSE.read_bytes(), env=env, cwd=folder,
                                stdout=subprocess.PIPE, check=True, timeout=45)
    return json.loads(result.stdout)


def validate(config, profile):
    site, port = PROFILES[profile]
    project = "e0" + profile
    services, networks, volumes = (config[k] for k in ("services", "networks", "volumes"))
    require(set(services) == set(MOUNTS), "Unexpected Compose service set")
    require(set(networks) == {"local", "ingress"} and networks["local"].get("internal") is True,
            "Internal network required")
    require(set(volumes) == set(TARGETS), "Unexpected volume set")
    for name, item in [*networks.items(), *volumes.items()]:
        require(not item.get("external") and item["name"] == project + "_" + name
                and not item.get("driver_opts") and item.get("driver", "local") ==
                ("bridge" if name in networks else "local"), "Shared or redirected resource")
    for name, service in services.items():
        front = name == "frontend"
        expected = {"local", "ingress"} if front else {"local"}
        image = "db" if name == "db" else "redis" if name.startswith("redis-") else "app"
        require(service["image"] == "offline:" + image, "Unexpected image substitution")
        require(set(service["networks"]) == expected and service["pull_policy"] == "never"
                and not any(service.get(k) for k in ("network_mode", "privileged", "volumes_from",
                                                    "build", "cap_add", "devices", "pid")), "Unsafe service")
        mounts = service.get("volumes", [])
        require(all(m["type"] == "volume" and m["target"] == TARGETS.get(m["source"])
                    and (m["source"] != "db-secret" or name == "secret-init"
                    or m.get("read_only") is True) for m in mounts)
                and len(mounts) == len(MOUNTS[name]) and {m["source"] for m in mounts} == MOUNTS[name],
                "Unexpected mount or writable secret")
        ports = service.get("ports", [])
        require(len(ports) == int(front), "Unexpected published port")
        if front:
            bound, = ports
            require((bound["host_ip"], str(bound["published"]), bound["target"], bound["protocol"]) ==
                    ("127.0.0.1", str(port), 8080, "tcp"), "Only loopback is permitted")
            require(service["environment"]["FRAPPE_SITE_NAME_HEADER"] == site, "Wrong frontend site")
        elif name not in {"db", "redis-cache", "redis-queue"}:
            require(service["environment"]["SAURES_SITE"] == site, "Wrong application site")
    reminders = services["reminders"]
    require(reminders["command"] == ["reminders"] and reminders["entrypoint"] ==
            ["/home/frappe/frappe-bench/env/bin/python", "/opt/saures/ops.py"], "Unexpected reminder command")
    return {"site": site, "loopback_port": port, "declared_services": sorted(services),
            "project_volumes": sorted(volumes), "ingress_services": ["frontend"]}


def collect(revision):
    tree = checkout(revision)
    source = digest(COMPOSE)
    profiles = {name: validate(render(name), name) for name in PROFILES}
    require(checkout(revision) == tree and digest(COMPOSE) == source, "Compose input changed")
    return {"revision": revision, "tree": tree, "compose_sha256": source, "profiles": profiles,
            "runtime_verified": False, "egress_verified": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", required=True)
    print(json.dumps(collect(parser.parse_args().revision), indent=2))
