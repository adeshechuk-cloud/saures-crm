"""Repack the pinned linux/amd64 CRM filesystem for the local VFS builder."""
import hashlib
import io
import json
import tarfile
from pathlib import Path

MANIFEST = "ghcr.io/frappe/crm@sha256:6eb72e0f296c795d731fab156e6f57f644c07c4395b96e637372fa3fbcc51491"
CONFIG = "640bcb2adb14cac38343ad93108c6d4c929b73237792105dc160f9be647f8adf"
# Uncompressed output of crane 0.22.1 export, without extracting onto the host.
LAYER = "552c6be5493ebc29c5c56ee4884bd6bd8daa7c7de999970376c3277e7f3329f5"


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def flat_config(data):
    if hashlib.sha256(data).hexdigest() != CONFIG:
        raise ValueError("Unexpected upstream config")
    config = json.loads(data)
    config["rootfs"] = {"type": "layers", "diff_ids": ["sha256:" + LAYER]}
    config.pop("history", None)
    return encode(config)


def entry(archive, name, size, stream):
    header = tarfile.TarInfo(name)
    header.size = size
    archive.addfile(header, stream)


def pack(folder):
    folder = Path(folder)
    config = flat_config((folder / "config.json").read_bytes())
    digest = hashlib.sha256(config).hexdigest()
    filename = digest + ".json"
    manifest = encode([{"Config": filename, "RepoTags": [], "Layers": ["layer.tar"]}])
    with (folder / "root.tar").open("rb") as layer:
        if hashlib.file_digest(layer, "sha256").hexdigest() != LAYER:
            raise ValueError("Unverified flat filesystem")
        size = layer.seek(0, 2)
        layer.seek(0)
        with tarfile.open(folder / "base.tar", "x") as archive:
            entry(archive, filename, len(config), io.BytesIO(config))
            entry(archive, "manifest.json", len(manifest), io.BytesIO(manifest))
            entry(archive, "layer.tar", size, layer)
    return "sha256:" + digest


FLAT_ID = "sha256:fd5face963438d7109fc4dc66947cd047cd8ba101ae9a0c0048b5c4c55b2a2fb"


def prepare_base(engine, folder):
    import subprocess

    with (folder / "config.json").open("xb") as stream:
        subprocess.run(["crane", "config", MANIFEST], check=True, stdout=stream, timeout=120)
    flat_config((folder / "config.json").read_bytes())
    subprocess.run(["crane", "export", MANIFEST, str(folder / "root.tar")],
                   check=True, timeout=2400)
    if pack(folder) != FLAT_ID:
        raise ValueError("Unexpected base image ID")
    engine.call("load", "-i", str(folder / "base.tar"), timeout=1800)
    verify_base(engine.image(FLAT_ID))


def verify_base(meta):
    if (meta["Id"] != FLAT_ID or meta["Os"] != "linux" or meta["Architecture"] != "amd64"
            or meta["RootFS"]["Layers"] != ["sha256:" + LAYER]):
        raise ValueError("Unexpected VFS base")
