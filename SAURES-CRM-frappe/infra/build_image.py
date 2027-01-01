"""Local candidate builds only. Never start a site or change its image lock."""
import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

import canonical_image as canonical
import local

sys.path.insert(0, str(local.INFRA.parent / "gates"))
import build as gate


def require_local(context, endpoint):
    if context != "default" or endpoint != "unix:///var/run/docker.sock":
        raise ValueError("Expected the local default Docker socket")
    path = Path("/var/run/docker.sock")
    if not path.is_socket() or path.resolve() not in (
        Path("/run/docker.sock"), Path("/run/codex-docker/docker.sock")
    ):
        raise ValueError("Unexpected local Docker socket")


class LinuxBuilder:
    context = "default"

    def __init__(self):
        if sys.platform != "linux" or any(
            key.startswith(("BUILDX_", "BUILDKIT_")) or
            key in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH")
            for key in os.environ
        ):
            raise ValueError("Linux required without Docker or builder overrides")
        context = local.run(["docker", "context", "show"])
        meta, = json.loads(local.run(["docker", "context", "inspect", "default"]))
        require_local(context, meta["Endpoints"]["docker"]["Host"])
        info = json.loads(self.call("info", "--format", "{{json .}}"))
        if info["OSType"] != "linux" or "name=rootless" not in info["SecurityOptions"]:
            raise ValueError("Only rootless local Linux Docker is supported")
        self.driver = info["Driver"]
        builder = self.call("buildx", "inspect", self.context)
        for key, value in (("Driver", "docker"), ("Endpoint", self.context), ("Status", "running")):
            if re.findall(rf"^{key}:\s+(\S+)", builder, re.MULTILINE) != [value]:
                raise ValueError("Unexpected builder " + key)

    def call(self, *args, **kwargs):
        # VFS deep-copies the entire image before each isolated validation.
        # Keep each check in a fresh container and budget separately for startup.
        if args[:1] == ("run",) and self.driver == "vfs":
            kwargs["timeout"] = kwargs.get("timeout", 120) + 900
        return local.run(["docker", "--context", self.context, *args], **kwargs)

    def image(self, name):
        return json.loads(self.call("image", "inspect", name))[0]


def build_once(engine, revision, base):
    evidence = gate.collect(revision)
    source = local.source_hash()
    with tempfile.TemporaryDirectory() as work:
        folder = Path(work) / "context"
        evidence["inputs_sha256"] = gate.stage(folder, source)
        for path in folder.rglob("*"):
            os.utime(path, (1798329600, 1798329600))
        gate.require(local.source_hash() == source, "Source drift during staging")
        iidfile = Path(work) / "iid"
        engine.call("buildx", "build", "--builder", engine.context, "--no-cache",
                    "--platform", "linux/amd64", "--network", "none", "--pull=false",
                    "--build-arg", "CRM_BASE=" + base, "--build-arg", "SOURCE_DATE_EPOCH=1798329600",
                    "--output", "type=docker,rewrite-timestamp=true", "--provenance=false",
                    "--iidfile", str(iidfile), str(folder), timeout=4200)
        image = iidfile.read_text().strip()
    return gate.verify_candidate(engine, image, base, revision, source, evidence)


def repeat_build(engine, revision, flat, repeat):
    base = gate.BASE
    if flat:
        canonical.verify_base(engine.image(canonical.FLAT_ID))
        base = canonical.FLAT_ID
        tag = "saures-crm-base:" + base.split(":")[1]
        if not engine.call("image", "ls", "--quiet", "--no-trunc", tag):
            engine.call("image", "tag", base, tag)
        canonical.verify_base(engine.image(tag))
        base = tag
    else:
        engine.image(base)
    runs = []
    for _ in range(2 if repeat else 1):
        evidence = build_once(engine, revision, base)
        result = evidence["local_build"]
        print(json.dumps(result, sort_keys=True), flush=True)
        runs.append((result["source_sha256"], result["image"]))
    if len(set(runs)) != 1:
        raise ValueError("Independent builds differ in sources or image ID")
    return runs[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", action="store_true")
    parser.add_argument("--flat", action="store_true")
    parser.add_argument("--prepare-base", action="store_true")
    parser.add_argument("--verify-base", action="store_true")
    args = parser.parse_args()
    if args.verify_base and (args.prepare_base or args.repeat or args.flat):
        parser.error("Use --verify-base separately")
    engine = LinuxBuilder()
    if args.verify_base:
        canonical.verify_base(engine.image(canonical.FLAT_ID))
        print("Verified linux/amd64 CRM base", canonical.FLAT_ID)
        return
    if args.prepare_base:
        if args.repeat or args.flat:
            parser.error("Use --prepare-base separately")
        with tempfile.TemporaryDirectory() as work:
            canonical.prepare_base(engine, Path(work))
        return
    revision = gate.git("rev-parse", "HEAD")
    gate.checkout(revision)
    print("Source SHA-256:", local.source_hash(), flush=True)
    if engine.driver == "vfs":
        layers = sum(line.startswith(("COPY ", "RUN ")) for line in
                     (local.INFRA / "Dockerfile").read_text().splitlines())
        size = engine.image(canonical.FLAT_ID if args.flat else gate.BASE)["Size"]
        if shutil.disk_usage(local.INFRA).free < size * layers:
            raise ValueError("Insufficient workspace for VFS layer copies")
    repeat_build(engine, revision, args.flat, args.repeat)


if __name__ == "__main__":
    try:
        main()
    except (local.Blocked, ValueError) as error:
        sys.exit(f"BLOCKED: {error}")
