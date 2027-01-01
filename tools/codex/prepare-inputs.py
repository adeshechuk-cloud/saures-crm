"""Stage pinned compilation inputs outside the checkout. Does not install packages."""
import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
INFRA = ROOT / "SAURES-CRM-frappe/infra"
EVIDENCE = ROOT / "work/frappe-adaptation-evidence"
EXPAT = EVIDENCE / "e1-55dd8d5"
LOCKS = {
    "xml": INFRA / "libxml2-inputs.sha256",
    "util": EVIDENCE / "e1-continuation/util-inputs.sha256",
    "expat": EXPAT / "expat-inputs.sha256",
    "media-tools": HERE / "devkit/media-tools.sha256",
}
POOL = dict(line.split() for line in (HERE / "devkit/debian-pool.tsv").read_text().splitlines())


def fetch(name, target):
    base = "https://deb.debian.org/debian/"
    extra = []
    if name == "upstream.patch":
        cfg = json.loads((EXPAT / "expat-package.json").read_text())
        url = cfg["patch_api"]
        extra = ["-H", cfg["header"]]
    else:
        filename = re.sub(r"_\d+%3a", "_", name)
        if "ubuntu" in name:
            base = "https://security.ubuntu.com/ubuntu/"
        if name.startswith("linux-libc-dev_"):
            base = "https://deb.debian.org/debian-security/"
            url = base + "pool/updates/main/l/linux/" + filename
        else:
            url = base + POOL[name.split("_")[0]] + "/" + filename
    subprocess.run(["curl", "--proto", "=https", "--proto-redir", "=https", "-fsSL",
                    "--max-time", "120", "--retry", "2", *extra, "-o", target, url], check=True)


def stage(work, groups):
    targets = {}
    for group in groups:
        for line in LOCKS[group].read_text().splitlines():
            sha, relative = line.split()
            if not re.fullmatch(r"(tools/)?[a-zA-Z0-9][a-zA-Z0-9._%+~-]*", relative):
                raise ValueError(relative)
            targets.setdefault((sha, Path(relative).name), []).append(work / group / relative)

    def verify(item):
        (sha, name), outputs = item
        cache = work / "parts" / name
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            source = Path(tmp) / name
            if cache.is_symlink():
                raise ValueError(f"Redirected input: {name}")
            if cache.exists():
                shutil.copyfile(cache, source)
            else:
                fetch(name, source)
            if hashlib.sha256(source.read_bytes()).hexdigest() != sha:
                raise ValueError(f"Checksum mismatch: {name}")
            for out in outputs:
                out.parent.mkdir(parents=True, exist_ok=True)
                with out.open("xb") as dest, source.open("rb") as src:
                    shutil.copyfileobj(src, dest)

    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        list(pool.map(verify, targets.items()))
    if "expat" in groups:
        shutil.copyfile(LOCKS["expat"], work / "expat/inputs.sha256")
    print(f"Verified {len(targets)} distinct inputs")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--group", choices=LOCKS, nargs="+", default=list(LOCKS))
    args = parser.parse_args()
    work = args.work.resolve()
    if work.is_relative_to(ROOT):
        parser.error("Use a new private directory outside the checkout")
    work.mkdir(mode=0o700, parents=True, exist_ok=True)
    if work.stat().st_uid != os.getuid() or work.stat().st_mode & 0o077:
        parser.error("Use a private working directory owned by the current user")
    if (work / "parts").is_symlink():
        parser.error("Redirected cache directory")
    for group in args.group:
        (work / group).mkdir(mode=0o700)
    stage(work, args.group)
