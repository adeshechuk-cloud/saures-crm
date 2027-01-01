"""Build and test an isolated candidate without touching the installed image lock or a site."""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

from check import PROFILE, ROOT, checkout, collect, git, require

sys.path.insert(0, str(PROFILE / "infra"))
import local

BASE = "ghcr.io/frappe/crm@sha256:c27868f8d1e9974247452f52839791835121c8984b1c9e3ba70fa968f7511a55"
PYTHON = "/home/frappe/frappe-bench/env/bin/python"
PIP_CHECK = """
import os, subprocess, sys, tempfile
os.environ.update(PIP_DISABLE_PIP_VERSION_CHECK="1", PIP_NO_INDEX="1", PIP_NO_CACHE_DIR="1")
with tempfile.TemporaryDirectory() as tmp:
    subprocess.run([sys.executable, "-I", "-B", "-m", "venv", tmp], check=True)
    subprocess.run([tmp + "/bin/python", "-I", "-B", "-m", "pip", "--python", sys.executable,
                    "check"], check=True)
"""
TESTS = """
import ctypes, sqlite3
for library in ("libacl.so.1", "libnss3.so", "libsqlite3.so.0", "libsystemd.so.0", "libudev.so.1"):
    ctypes.CDLL(library)
assert sqlite3.sqlite_version == "3.55.0"
assert sqlite3.connect(":memory:").execute("PRAGMA integrity_check").fetchone() == ("ok",)
import json, sys, unittest
from importlib.metadata import version, requires
from importlib.util import find_spec
from io import BytesIO
import frappe
from frappe import app, saures_json
from frappe.utils import pdf
import pdfkit
from pypdf import PdfReader, PdfWriter
assert frappe.__version__ == version("frappe") == "16.67.1+saures.2"
from pathlib import Path
from frappe.database.mariadb.database import MariaDBDatabase
assert not any(Path("/usr/lib").rglob("liblastlog2.so*"))
assert find_spec("pip") is find_spec("orjson") is find_spec("psycopg2") is None
assert not any(dep.lower().startswith(("orjson", "psycopg2")) for dep in requires("frappe"))
assert not any(Path(sys.prefix).rglob("libkrb5*.so*"))
assert version("pypdf") == "7.4.2"
import plutoprint
from frappe.utils.pdf_generator import pluto
assert version("plutoprint") == "0.24.0"
html = "<p>SAURES CRM 42</p>"
assert pluto.plutoprint_can_render(html)
book = plutoprint.Book()
book.load_html(html)
rendered = BytesIO()
book.write_to_pdf_stream(rendered)
assert len(PdfReader(rendered).pages) == 1
assert pdfkit.api.PDFKit is pdfkit.pdfkit.PDFKit is pdfkit.PDFKit is pdf.FrappePDFKit
assert pdf.FrappePDFKit._find_options_in_meta(None, '<meta name="pdfkit-page-size" content="A5">') == {}
stream = BytesIO()
writer = PdfWriter()
writer.add_blank_page(width=100, height=150)
writer.write(stream)
assert len(PdfReader(stream, strict=True).pages) == 1
from frappe.utils import data, response
from frappe.utils.safe_exec import SAFE_ORJSON
assert app.orjson is data.orjson is response.orjson is saures_json
assert SAFE_ORJSON["loads"] is saures_json.loads
assert data.orjson_dumps({"state": True}) == '{"state":true}'
from frappe.database.database import Database
from inspect import signature
assert "for_update" in signature(Database.get_values).parameters
suite = unittest.defaultTestLoader.discover("apps/saures_crm/tests")
runner = unittest.TextTestRunner()
result = runner.run(suite)
if not result.wasSuccessful() or result.skipped or not result.testsRun:
    sys.exit(1)
print(json.dumps({"passed": result.testsRun, "skipped": len(result.skipped)}))
"""


def local_builder():
    require(not any(key.startswith(("BUILDX_", "BUILDKIT_")) for key in os.environ),
            "External builder overrides refused")
    engine = local.Docker()
    info = engine.call("buildx", "inspect", engine.context)
    require(re.findall(r"^Driver:\s+(\S+)", info, re.MULTILINE) == ["docker"] and
            re.findall(r"^Endpoint:\s+(\S+)", info, re.MULTILINE) == [engine.context],
            "Unexpected build driver or endpoint")
    return engine


def stage(folder, expected):
    inputs = local.input_files()
    # local.py also enumerates ignored/untracked files. Only package reviewed app files.
    app = {str(p.relative_to(ROOT).as_posix()) for key, p in inputs.items() if key.startswith("app/")}
    require(app == set(git("ls-files", "SAURES-CRM-frappe/app/saures_crm").splitlines()),
            "Unexpected app build inputs")
    copies = {}
    for key, path in inputs.items():
        relative = key.removeprefix("infra/") if key.startswith("infra/") else "saures_crm/" + key.removeprefix("app/")
        dest = folder / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
        copies[key] = dest
    files = {path for path in folder.rglob("*") if path.is_file() or path.is_symlink()}
    require(files == set(copies.values()) and not any(p.is_symlink() for p in files), "Unexpected staged file")
    # Docker preserves the context modes. A private host umask must not
    # prevent the unprivileged build user from reading the reviewed inputs.
    # Only normalize the disposable copies under the private temp directory.
    for path in folder.rglob("*"):
        path.chmod(0o755 if path.is_dir() else 0o644)
    actual = {key: local.digest(path) for key, path in copies.items()}
    require(hashlib.sha256(json.dumps(actual, sort_keys=True).encode()).hexdigest() == expected,
            "Staged build input mismatch")


    return actual


def build(revision, *, stage_only=False):
    evidence = collect(revision)
    source = local.source_hash()
    with tempfile.TemporaryDirectory() as work:
        folder = Path(work) / "context"
        evidence["inputs_sha256"] = stage(folder, source)
        require(local.source_hash() == source, "Source drift during staging")
        if stage_only:
            require(checkout(revision) == evidence["tree"], "Checkout changed during staging")
            evidence["staging"] = {
                "source_sha256": source, "image_built": False, "site_started": False,
                "files": sum(p.is_file() for p in folder.rglob("*")),
            }
            return evidence
        engine = local_builder()
        engine.image(BASE)
        iidfile = Path(work) / "iid"
        engine.call("build", "--builder", engine.context, "--platform", "linux/amd64", "--network", "none", "--pull=false",
                    "--build-arg", "CRM_BASE=" + BASE, "--iidfile", str(iidfile), str(folder), timeout=4200)
        image = iidfile.read_text().strip()
    return verify_candidate(engine, image, BASE, revision, source, evidence)


def verify_candidate(engine, image, base, revision, source, evidence):
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", image), "Invalid image ID")
    run = ("run", "--rm", "--network", "none", "--pull", "never", "--platform", "linux/amd64",
           "--user", "frappe", "--entrypoint", PYTHON, image, "-B")
    versions = json.loads(engine.call(*run, "/opt/saures/verify_upstream.py", timeout=600))
    require((versions["crm"], versions["frappe"], versions["verified_files"]) ==
            ("16.10.0", "16.67.1+saures.2", 1264), "Unexpected upstream version")
    engine.call(*run, "-I", "-c", PIP_CHECK, timeout=180)
    results = json.loads(engine.call(*run, "-c", TESTS, timeout=1200))
    require(checkout(revision) == evidence["tree"] and local.source_hash() == source, "Source drift")
    evidence["local_build"] = {
        "image": image, "base": base, "source_sha256": source, "versions": versions,
        "tests": results, "pip_check": True, "site_started": False,
        "platform": "linux/amd64", "network": "none",
    }
    return evidence


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--stage-only", action="store_true", help="Check build inputs without Docker")
    args = parser.parse_args()
    print(json.dumps(build(args.revision, stage_only=args.stage_only), ensure_ascii=False, indent=2))
