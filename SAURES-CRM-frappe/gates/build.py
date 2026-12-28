"""Build and test an isolated candidate without touching the installed image lock or a site."""
import argparse
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

from check import ROOT, PROFILE, checkout, collect, git, require

sys.path.insert(0, str(PROFILE / "infra"))
import local

BASE = "ghcr.io/frappe/crm@sha256:c27868f8d1e9974247452f52839791835121c8984b1c9e3ba70fa968f7511a55"
PYTHON = "/home/frappe/frappe-bench/env/bin/python"
TESTS = """
import json, sys, unittest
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


def stage(folder):
    inputs = local.input_files()
    # local.py also enumerates ignored/untracked files. Only package reviewed app files.
    app = {str(p.relative_to(ROOT).as_posix()) for key, p in inputs.items() if key.startswith("app/")}
    require(app == set(git("ls-files", "SAURES-CRM-frappe/app/saures_crm").splitlines()),
            "Unexpected app build inputs")
    for key, path in inputs.items():
        relative = key.removeprefix("infra/") if key.startswith("infra/") else "saures_crm/" + key.removeprefix("app/")
        dest = folder / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)


def build(revision):
    evidence = collect(revision)
    engine = local.Docker()
    engine.image(BASE)
    source = local.source_hash()
    with tempfile.TemporaryDirectory() as work:
        folder = Path(work) / "context"
        stage(folder)
        require(local.source_hash() == source, "Source drift during staging")
        iidfile = Path(work) / "iid"
        engine.call("build", "--platform", "linux/amd64", "--network", "none", "--pull=false",
                    "--build-arg", "CRM_BASE=" + BASE, "--iidfile", str(iidfile), str(folder), timeout=1800)
        image = iidfile.read_text().strip()
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", image), "Invalid image ID")
    run = ("run", "--rm", "--network", "none", "--pull", "never", "--platform", "linux/amd64",
           "--user", "frappe", "--entrypoint", PYTHON, image, "-B")
    versions = json.loads(engine.call(*run, "/opt/saures/verify_upstream.py", timeout=600))
    require((versions["crm"], versions["frappe"], versions["verified_files"]) ==
            ("16.10.0", "16.67.1", 1264), "Unexpected upstream version")
    results = json.loads(engine.call(*run, "-c", TESTS, timeout=1200))
    require(checkout(revision) == evidence["tree"] and local.source_hash() == source, "Source drift")
    evidence["local_build"] = dict(image=image, base=BASE, source_sha256=source, versions=versions,
                                   tests=results, site_started=False)
    return evidence


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", required=True)
    print(json.dumps(build(parser.parse_args().revision), ensure_ascii=False, indent=2))
