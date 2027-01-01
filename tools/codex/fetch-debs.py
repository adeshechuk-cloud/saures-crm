#!/usr/bin/env python3
"""Populate the Linux Frappe DEB cache using the repository's exact lock files."""

import argparse
import hashlib
import re
import shutil
import stat
import tempfile
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

INFRA = Path(__file__).absolute().parents[2] / "SAURES-CRM-frappe" / "infra"
GROUPS = ("os-patches", "util-patches", "expat-patches", "xml-patches")
DEBIAN_SOURCES = {
    "chromium-common": "c/chromium",
    "chromium-headless-shell": "c/chromium",
    "libmariadb3": "m/mariadb",
    "mariadb-client": "m/mariadb",
    "mariadb-client-core": "m/mariadb",
    "mariadb-common": "m/mariadb",
    "login.defs": "s/shadow",
    "passwd": "s/shadow",
}
OFFICIAL_HOSTS = {"deb.debian.org", "security.debian.org", "nginx.org"}


class OfficialRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, url):
        endpoint = urlsplit(url)
        if endpoint.scheme != "https" or endpoint.netloc not in OFFICIAL_HOSTS:
            raise OSError("Unapproved package redirect")
        return super().redirect_request(request, response, code, message, headers, url)


def regular_path(path):
    for parent in path.parents:
        if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
            raise ValueError(f"Redirected or invalid package directory: {parent}")
    if path.is_symlink() or (path.exists() and not stat.S_ISREG(path.stat().st_mode)):
        raise ValueError(f"Redirected or invalid package file: {path}")
    return path


def read_lock(group):
    lock = regular_path(INFRA / f"{group}.lock")
    entries = {}
    for line in lock.read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(
            r"([a-f0-9]{64})[ \t]+([a-z0-9][a-z0-9+.-]*_(?:[0-9]+%3a)?"
            r"[0-9][a-zA-Z0-9+.~\-]*_(?:amd64|all)\.deb)",
            line,
        )
        if not match or match[2] in entries:
            raise ValueError(f"Invalid or duplicate package in {lock.name}")
        entries[match[2]] = match[1]
    if not entries:
        raise ValueError(f"Empty lock: {lock.name}")
    return entries


def urls(group, filename):
    if group != "os-patches":
        return ()
    package, version, architecture = filename.split("_")
    epochless = version.split("%3a", 1)[-1]
    remote = f"{package}_{epochless}_{architecture}"
    if package == "nginx":
        return (f"https://nginx.org/packages/debian/pool/nginx/n/nginx/{remote}",)
    pool = DEBIAN_SOURCES.get(package)
    if pool is None:
        raise ValueError(f"No official package URL configured for {package}")
    return (
        f"https://deb.debian.org/debian-security/pool/updates/main/{pool}/{remote}",
        f"https://deb.debian.org/debian/pool/main/{pool}/{remote}",
    )


def checksum(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def install_candidate(read, target, expected):
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".fetch-deb-", dir=target.parent) as folder:
        package = Path(folder) / target.name
        with package.open("xb") as file:
            shutil.copyfileobj(read, file)
        if checksum(package) != expected:
            raise ValueError("SHA-256 mismatch")
        try:
            target.hardlink_to(package)
        except FileExistsError:
            if checksum(regular_path(target)) != expected:
                raise ValueError("Existing cache file has the wrong SHA-256") from None


def populate(opener, group, name, digest, cache):
    target = regular_path(INFRA / ".runtime" / group / name)
    if target.exists():
        if checksum(target) != digest:
            raise ValueError("Existing cache file has the wrong SHA-256")
        return "verified cache"

    if cache:
        package = regular_path(cache / group / name)
        if package.exists():
            with package.open("rb") as file:
                install_candidate(file, target, digest)
            return "imported verified package"

    sources = urls(group, name)
    if not sources:
        raise ValueError("requires exact locally rebuilt DEB in --cache FROM/<group>/")
    failures = []
    for url in sources:
        try:
            with opener.open(url, timeout=60) as response:
                install_candidate(response, target, digest)
            return "verified official download"
        except (OSError, ValueError) as error:
            failures.append(str(error))
    raise ValueError("official downloads failed: " + "; ".join(failures))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", nargs="+", choices=GROUPS, default=GROUPS)
    parser.add_argument("--cache", type=Path, help="Local verified DEBs in <cache>/<group>/<name>")
    args = parser.parse_args()
    cache = args.cache.absolute() if args.cache else None
    manifests = {group: read_lock(group) for group in args.group}
    opener = build_opener(OfficialRedirect)
    failed = False
    for group, entries in manifests.items():
        for name, digest in entries.items():
            try:
                status = populate(opener, group, name, digest, cache)
                print(f"PASS {group}/{name}: {status}", flush=True)
            except (OSError, ValueError) as error:
                print(f"BLOCKED {group}/{name}: {error}", flush=True)
                failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
