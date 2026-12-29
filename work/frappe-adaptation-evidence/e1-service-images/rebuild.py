"""Build and test auxiliary B01 images locally. No Compose project or existing site is changed."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "SAURES-CRM-frappe/gates"))
import build


def prepare(stage, cache):
    for name in ("Dockerfile", "packages.lock"):
        (stage/name).write_bytes((HERE/name).read_bytes())
    for row in (stage/"packages.lock").read_text().splitlines():
        digest, name = row.split()
        if not re.fullmatch(r"(deb|apk)/[a-zA-Z0-9_.+\-]+\.(deb|apk)", name):
            raise ValueError("Bad package name")
        folder, package = name.split("/")
        prefix = ("https://security.ubuntu.com/ubuntu/pool/main/s/shadow/" if folder == "deb"
                  else "https://dl-cdn.alpinelinux.org/alpine/v3.22/main/x86_64/")
        target = stage/name
        target.parent.mkdir(exist_ok=True)
        if cache:
            data = (cache/name).read_bytes()
        else:
            data = subprocess.check_output(["curl", "-q", "-fsSL", "--proto", "=https",
                                            "--max-time", "90", prefix+package], timeout=100)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("Package mismatch: "+package)
        target.write_bytes(data)


def qualify(engine, stage, component, user, folder):
    iid = stage.parent/(component+".iid")
    engine.call("buildx", "build", "--builder", engine.context, "--platform", "linux/amd64",
                "--pull=false", "--network=none", "--provenance=false", "--load", "--target",
                component, "--iidfile", str(iid), str(stage), timeout=300)
    image = iid.read_text().strip()
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image) or engine.image(image)["Id"] != image:
        raise ValueError("Invalid build identity")
    test = (HERE/("check-"+component+".sh")).read_bytes()
    result = engine.call("run", "-i", "--rm", "--pull", "never", "--platform", "linux/amd64",
                         "--network", "none", "--cpus", "1", "--memory", "640m", "--user", user,
                         "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                         "--tmpfs", folder+":uid=999,mode=0700,size=380m", "--entrypoint", "sh",
                         image, "-s", payload=test, timeout=350)
    return {"image":image, "test":result.splitlines()}


if __name__ == "__main__":
    os.umask(0o077)
    if len(sys.argv) > 2:
        raise SystemExit("Usage: rebuild.py [directory with deb and apk folders]")
    engine = build.local_builder()
    with TemporaryDirectory() as root:
        stage = Path(root)/"build"
        stage.mkdir()
        prepare(stage, Path(sys.argv[1]) if len(sys.argv) == 2 else None)
        print(json.dumps({key:qualify(engine, stage, key, user, path)
                          for key,user,path in [("db","mysql","/var/lib/mysql"),("cache","redis","/data")]},
                         indent=2))
