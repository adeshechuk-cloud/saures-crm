"""Verify the B01 util-linux evidence and historical Git inputs without starting Docker."""
from collections import Counter
from hashlib import sha256
import csv
import json
from pathlib import Path
import subprocess

if not __debug__:
    raise SystemExit("Assertions required")
root = Path(__file__).resolve().parent
folder = root / "e1-e62d093"
EVIDENCE_REV = "588e22eaee0a78806e9c327d5a5f48f229ccd435"


def read(name):
    return json.loads((folder / (name + ".json")).read_bytes())


def git(*args):
    return subprocess.check_output(["git", *args], cwd=root.parents[1])


sums = (folder / "checksums.sha256").read_text().splitlines()
assert sums == [sha256(p.read_bytes()).hexdigest()+"  "+p.name for p in sorted(folder.iterdir())
                if p.name != "checksums.sha256" and p.is_file() and not p.is_symlink()]
build, ci, verified = read("build"), read("github"), read("verified-build")
first, revision = build["revision"], ci["revision"]
assert git("diff", "--name-only", first, revision).splitlines() == [b".github/workflows/frappe-checks.yml"]
assert verified["revision"] == revision and verified["tree"] == ci["tree"]
for report in (build, verified):
    sha = report["revision"]
    assert git("rev-parse", sha+"^{tree}").decode().strip() == report["tree"]
    assert all(sha256(git("show", sha+":"+path)).hexdigest() == digest
               for path, digest in report["controls_sha256"].items())
    # Verify the other two SHA-256 values flagged by Gitleaks alongside gates/access.md.
    for module in ("catalog_import", "counterparty"):
        path = f"saures_crm/{module}/api.py"
        data = git("show", sha+":SAURES-CRM-frappe/app/saures_crm/"+path)
        assert sha256(data).hexdigest() == report["inputs_sha256"]["app/"+path]
    assert report["review"] == "REVIEW_PENDING" and not report["promotion_allowed"]
assert ci["run_id"] == 52526612534 and ci["attempt"] == 1
assert build["inputs_sha256"] == verified["inputs_sha256"] and len(build["inputs_sha256"]) == 197
local = build["local_build"]
rebuilt = verified["local_build"]
assert rebuilt == {**local, "image":rebuilt["image"]}
first_image, second_image = read("compare")
assert first_image["image"] == local["image"] and second_image["image"] == rebuilt["image"]
assert first_image == {**second_image, "image":local["image"]}
assert len(first_image["layers"]) == 48 and first_image["arch"] == "amd64" and first_image["os"] == "linux"
assert local["tests"] == {"passed":109, "skipped":0} and local["pip_check"]
assert sha256(json.dumps(build["inputs_sha256"], sort_keys=True).encode()).hexdigest() == local["source_sha256"]
image = local["image"]
installed, suite = read("installed"), read("suite")
probes = read("probes")
assert probes["image"] == image
for filename in ("e1-util-files.py", "e1-framework-smoke.py"):
    original = git("show", EVIDENCE_REV + ":work/frappe-adaptation-evidence/" + filename)
    assert sha256(original).hexdigest() == probes["files"][filename]
for filename in ("e1-e62d093/installed.json", "e1-e62d093/framework.txt"):
    assert sha256((root / filename).read_bytes()).hexdigest() == probes["files"][filename]
assert [sum(p[k] for p in installed.values()) for k in ("files","links","excluded_documentation")] == [134,11,156]
lock = git("show", first+":SAURES-CRM-frappe/infra/util-patches.lock").decode().splitlines()
assert len(lock) == len(installed) == 8
for row in lock:
    digest, deb = row.split()
    assert installed[deb.split("_")[0]]["sha256"] == build["inputs_sha256"]["infra/util-patches/"+deb] == digest
assert suite["failed"] == suite["repeat_failed"] == ["lsfd/mkfds-directory","lsfd/mkfds-multiplexing","lsfd/mkfds-symlink"]
assert suite["full_tests"] == 368 and suite["skipped_reports"] == 184 and "util-linux-extra" not in installed
elf = read("elf")
assert elf["image"] == image and elf["libxml2_sha256"] == elf["extracted_sha256"] == read("../e1-bb8bfde/elf")["libxml2_sha256"]
scans = read("scans")
summary = {s["service"]:s for s in scans["scans"]}
post = scans["post"]
assert post["app"]["image"] == image and post["app"]["unique_cve"] == 39
for part in ("app","db","cache"):
    before, after = summary["exact" if part == "app" else part], post[part]
    assert before["image"] == after["image"] and before["counts"] == after["counts"]
    assert before["scan"] < after["scan"] and after["identical_finding_keys"]
assert post["cache"]["counts"] == post["db"]["counts"] == {}
with (folder / "trivy.tsv").open() as stream:
    rows = list(csv.DictReader(stream, delimiter="\t"))
assert Counter(r["Severity"] for r in rows) == post["app"]["counts"] == {"CRITICAL":1,"HIGH":77}
rescan = read("verified-scan")
assert rescan["image"] == rebuilt["image"] and rescan["db_updated"] == scans["db_updated"]
keys = sorted(tuple(r[k] for k in ("Type","Severity","Package","ID","Installed","Fixed")) for r in rows)
assert sha256(json.dumps(keys).encode()).hexdigest() == rescan["rows_sha256"]
for pkg, meta in installed.items():
    hits = [r for r in rows if r["Package"] == pkg]
    assert len(hits) == 4 and sorted(r["ID"] for r in hits) == summary["exact"]["updated_ids"]
    assert all(r["Installed"] == meta["version"] and r["Severity"] == "HIGH" and r["Fixed"] == "-" for r in hits)
site, services = read("start"), read("services")
assert site == read("end") and site["image"] == image and len(services) == 8
assert site["containers"].keys() == services.keys()
for name, ref in services.items():
    assert ref == post["db" if name=="db" else "cache" if name.startswith("redis-") else "app"]["image"]
assert read("storage-before") == read("storage-after")
for record in read("runtime")["app"].values():
    assert record["NoNewPrivs"] == "1" and record["CapEff"] == record["CapBnd"] == "0"*16
qa = read("qa")
assert qa["prior"] == "GATE_PASS_TECH" and sum(qa["inventory_counts"]) == 73
assert "usability" in qa["usability.txt"]["passed"] and "restoredFiles" in qa["target-browser.txt"]["passed"]
r, q, corrupt = read("recovery"), read("queue"), read("corrupt")
assert r["source"] == site["project"] != r["target"] == read("storage-target")["project"]
for key in ("image","snapshot","cutoff"):
    assert q[key] == r[key] == corrupt[key]
assert r["image"] == image and r["corrupt_rejected"] and r["pitr_rows"] == [1,2]
assert len(corrupt["rejected"]) == 4 and all(corrupt["rejected"].values()) and corrupt["original_unchanged"]
assert q["original_rdb_unchanged"] and q["redis_restarted"] and q["first"]["calls"] == 1
assert q["restart"]["calls"] == q["restart"]["pending"] == q["restart"]["intermediate"] == 0
obs = read("obs")
assert obs["ping"]["project"] == site["project"] and obs["ping"]["image"] == image
assert obs["ping"]["ping_status"] == 200 and obs["tls"]["websocket"] == 101
assert obs["tls"]["wrong_name"] == obs["tls"]["untrusted"] == "rejected"
report, health, minutes = obs["report"], obs["health"], obs["minutes"]
assert [m["end"] for m in minutes] == list(range(report["window_epoch"]-240, report["window_epoch"]+1, 60))
assert report["transport_errors"] == 0 and sum(m["requests"] for m in minutes) == 59
assert all(m["requests"] > 0 and m["errors_5xx"] == 0 for m in minutes)
assert health["queue"] == health["cache"] == "PONG" and health["worker_running"] and health["scheduler_running"]
assert report["assessment"]["live"] and report["assessment"]["readiness"] == "READY"
assert report["assessment"]["alerts"] == obs["qa"]["received"]["live_window"] == ["BACKUP_MISSING","BINLOG_MISSING"]
assert obs["qa"]["acknowledged"] == 1 and not obs["qa"]["operator_notified"] and not report["operator_notified"]
print("B01", image, "verified. SEC-01 1/77. G-E1 OPEN.")
