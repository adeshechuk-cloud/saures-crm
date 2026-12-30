"""Check an offline derivative of the existing local B01 application. No site or service."""
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

if not __debug__:
    raise SystemExit("Assertions required")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "SAURES-CRM-frappe/gates"))
import build

base = json.loads((HERE / "e1-444630f/gateway-scans.json").read_bytes())["images"]["app"]
reference = (HERE / "e1-4fc378e/client.json").read_bytes()
reference_sha = sha256(reference).hexdigest()
assert reference_sha == "d9d91089527df3a54c4d563d103120e25f2122a617e40f47ddfadcaf1b148ff9"
trial = json.loads(reference)
assert trial["baseline_image"] == base and trial["scope"] == "debian_metadata_trial_only"
# Derived from the trial-2 status member pinned by client.json. Ignore dates,
# stanza order and field order. Keep the original Debian Source field verbatim.
INVENTORY_SHA = "dee700f74ff3347658bb09854bbe0a7a03368ad6592e8a9157d96e3ac9b8e009"
CLIENT_CHECK = r"""
if not __debug__:
    raise SystemExit("Assertions required")

def check_client(trial):
    from hashlib import sha256
    import json, os
    from pathlib import Path

    database = Path("/var/lib/dpkg/status")
    assert database.is_file() and not database.is_symlink()
    packages = {}
    for block in database.read_text().strip().split("\n\n"):
        fields = {}
        for line in block.splitlines():
            if line[0].isspace():
                continue
            key, value = line.split(":", 1)
            assert key not in fields
            fields[key] = value.strip()
        name = fields["Package"]
        assert name not in packages and fields["Status"] == "install ok installed"
        packages[name] = fields
    assert len(packages) == trial["trial_debian"]["packages"]
    assert packages.keys().isdisjoint(trial["removed_packages"])
    assert packages["perl-base"]["Essential"] == "yes"
    tools = packages[trial["added_package"]]
    assert tools["Version"] == trial["version"]
    assert tools["Source"] == trial["source"] + " (" + trial["source_version"] + ")"
    rows = [[n, p.get("Source", ""), p["Status"], p["Version"], p["Architecture"]]
            for n, p in sorted(packages.items())]
    digest = sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()
    assert digest == expected_inventory

    # Official amd64 mariadb-client-core and mariadb-client, pinned in os-patches.lock.
    binaries = Path("/usr/bin")
    for command, expected in {
        "mariadb": "373ee947212a6fc35f5c6a705b14e2a7461dcd28c46baac6a562b2810a59d5f4",
        "mariadb-admin": "7af9a8469fdc53ee8ed5d0a5ade915623525085967a336844b138ec828324a17",
        "mariadb-binlog": "439fdeb111dc89e5e7048a320595ae149e449fc6b9f691197682c196eb1c50ff",
        "mariadb-dump": "683411e613aaec56ac7e2ec57783443ac178b8a3e1a9d5c70bff34770f3abc4b",
    }.items():
        path = binaries / command
        assert path.is_file() and not path.is_symlink() and os.access(path, os.X_OK)
        assert sha256(path.read_bytes()).hexdigest() == expected, command
    for alias, target in (("mysql", "mariadb"), ("mysqladmin", "mariadb-admin"), ("mysqldump", "mariadb-dump")):
        path = binaries / alias
        assert path.is_symlink() and os.readlink(path) == target, alias
    return digest

print(check_client(trial))
"""
prefix = f"trial = {trial!r}\nexpected_inventory = {INVENTORY_SHA!r}\n" + CLIENT_CHECK
candidate, = sys.argv[1:]
assert re.fullmatch("sha256:[0-9a-f]{64}", candidate) and candidate != base
engine = build.local.Docker()
parent = engine.image(base)
child = engine.image(candidate)
assert parent["Id"] == base and child["Id"] == candidate
layers = parent["RootFS"]["Layers"]
assert len(child["RootFS"]["Layers"]) > len(layers) and child["RootFS"]["Layers"][:len(layers)] == layers
assert child["Os"] == "linux" and child["Architecture"] == "amd64"
for field in ("User", "WorkingDir", "Entrypoint", "Cmd", "Env", "ExposedPorts", "Volumes"):
    assert child["Config"].get(field) == parent["Config"].get(field), field
assert child["Config"]["User"] == "frappe"
run = ("run", "--rm", "--network", "none", "--pull", "never", "--platform", "linux/amd64",
       "--user", "frappe", "--entrypoint", build.PYTHON, candidate, "-B")
versions = json.loads(engine.call(*run, "/opt/saures/verify_upstream.py", timeout=600))
assert (versions["crm"], versions["frappe"], versions["verified_files"]) == ("16.10.0", "16.67.1+saures.2", 1264)
engine.call(*run, "-I", "-c", build.PIP_CHECK, timeout=180)
verified, result = engine.call(*run, "-c", prefix + build.TESTS, timeout=1200).splitlines()
assert verified == INVENTORY_SHA
tests = json.loads(result)
assert tests["passed"] >= 117 and tests["skipped"] == 0
print(json.dumps(dict(base=base, image=candidate, versions=versions, tests=tests, pip_check=True,
                      client_reference_sha256=reference_sha, package_inventory_sha256=verified,
                      base_layers=len(layers), network="none", site_started=False), indent=2))
