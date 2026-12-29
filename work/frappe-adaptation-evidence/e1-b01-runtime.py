"""Inspect only the verified synthetic services, emitting no secrets or environment values."""
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path("infra").resolve()))
import b01
import local

image, project = sys.argv[1:]
if not __debug__ or not re.fullmatch("sha256:[a-f0-9]{64}", image):
    raise ValueError("Exact image and assertions required")
commands = """
set -eu
test -z "${DISPLAY:-}" && test ! -e /tmp/.X11-unix
test "$(id -u)" != 0
grep -E '^(NoNewPrivs|CapEff|CapBnd|Seccomp):' /proc/1/status
locale charmap
"""
with local.operation_lock():
    engine = b01.Docker(local.STATE / ("b01-" + image[7:19]))
    record = local.read_json(engine.directory / "owner.json")
    assert record["kind"] == "b01" and record["stage"] == "ready" and record["restricted"]
    assert record["image_id"] == image and record["project"] == project
    resources = engine.ownership(record)
    ids = b01.verify_inventory(resources, record)
    services = {}
    for service in b01.SERVICES:
        output = engine.call("exec", ids[service], "sh", "-c", commands).splitlines()
        assert output[-1] == "UTF-8"
        flags = {k:v.strip() for k,v in (line.split(":",1) for line in output[:-1])}
        assert flags == dict(NoNewPrivs="1", CapEff="0"*16, CapBnd="0"*16, Seccomp="2")
        services[service] = dict(flags, x11=False, locale=output[-1])
    tools = engine.call("exec", ids["backend"], "sh", "-c", """
for name in mount nsenter krb5kdc kadmind systemd-homed dpkg-source sqlite3 infocmp thunderbird curl kadmin.local; do
    if command -v "$name" >/dev/null; then echo "$name present"; else echo "$name absent"; fi
done
test ! -e /usr/lib/systemd/systemd-homed
""")
    print(json.dumps(dict(image=image, project=project, app=services,
                          binaries=dict(row.split() for row in tools.splitlines())), indent=2))
