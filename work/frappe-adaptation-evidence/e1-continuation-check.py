"""Verify the follow-up evidence against the tested bb8bfde build, without a running site."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

if not __debug__:
    raise SystemExit("Enable assertions")

root = Path(__file__).resolve().parent
run = root / "e1-continuation"
prior = root / "e1-bb8bfde"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def read(file, folder=run):
    return json.loads((folder / file).read_bytes())


subprocess.run([sys.executable, "-B", str(root / "pre-stage11-check.py"), "--runtime"], check=True)
files = {}
for line in (run / "checksums.sha256").read_text().splitlines():
    checksum, name = line.split("  ")
    assert Path(name).name == name and name not in files and not (run / name).is_symlink()
    assert digest(run / name) == checksum
    files[name] = checksum
assert set(files) == {p.name for p in run.iterdir() if p.name != "checksums.sha256"}
build = read("build.json", prior)
image = build["local_build"]["image"]
baseline, rescan = read("scans.json", prior), read("rescan.json")
assert (baseline["trivy"], baseline["profile"]) == (rescan["trivy"], rescan["profile"])
reference = {s["service"]: s for s in baseline["scans"]}
assert sorted(r["service"] for r in rescan["scans"]) == ["app", "cache", "db"]
for row in rescan["scans"]:
    old = reference[row["service"]]
    assert all(old[k] == row[k] for k in ("image", "counts", "layers"))
    assert old["sha256"] == row["previous_sha256"] and old["db_updated"] == rescan["db_updated"]
    assert old["scan"] < row["scan"] and row["sha256"] != old["sha256"]
    assert len(bytes.fromhex(row["sha256"])) == 32 and row["identical_finding_keys"] is True
    assert row["unique_cve"] == (39 if row["service"] == "app" else 0)
    assert row["sha256"] in (root / "e1-interrupt-audit.md").read_text()
rec, elf = read("recovery.json", prior), read("elf.json", prior)
xml = read("xml-reproduction.json")
assert xml["candidate_image"] == image and xml["candidate"] == build["revision"]
assert xml["network"] == "none" and xml["exit_code"] == 0 and xml["patch_count"] == 48
assert xml["source_files"] == 4 and xml["tool_debs"] == 75
for file, key in (("libxml2-inputs.sha256","inputs"), ("libxml2-rebuild.sh","script"), ("xml-patches.lock","lock")):
    assert xml[key+"_sha256"] == build["controls_sha256"]["SAURES-CRM-frappe/infra/"+file]
assert xml["deb_byte_equal"] and xml["elf_byte_equal"] and xml["entry_comparison_equal"]
for name in ("independent", "reference"):
    assert xml[name]["deb_sha256"] == elf["sha256"] and xml[name]["elf_sha256"] == elf["libxml2_sha256"]
assert xml["buildinfo_fields_changed"] == ["Build-Date"] and xml["buildinfo_sha256_list_equal"]
assert files["xml-reproduction.buildinfo"] == xml["buildinfo_rebuild_sha256"]
info = (run / "xml-reproduction.buildinfo").read_text().splitlines()
assert len(xml["package_hashes_sha256"]) == 5
assert all(" "+h.strip() in info for h in xml["package_hashes_sha256"])
signed = (run / "debian-sources.txt").read_text().splitlines()
for fingerprint in ("469CBAA776FDB1FCD475B304D39A499C3C21A552","8069606DEB246B28B2B8F9B4478B634428A36B72"):
    assert sum(line.startswith("[GNUPG:] VALIDSIG "+fingerprint+" ") for line in signed) == 1
inputs = (root.parents[1] / "SAURES-CRM-frappe/infra/libxml2-inputs.sha256").read_text()
assert all(line.split()[0]+"  "+line.split()[-1] in inputs for line in signed if " libxml2_" in line)
assert len([line for line in signed if " libxml2_" in line]) == 3
assert any(line.startswith("23501bc9fe62d130aaebc7d75eb9c3c8d0f7284075d1dae743a2889d15d8b692  ")
           and line.endswith("/util-linux_2.42.4-1.dsc") for line in signed)

queue = read("res-queue.json")
assert all(queue[k] == rec[k] for k in ("image","snapshot","cutoff"))
assert queue["redis_image"] == read("storage-before.json", prior)["storage"]["redis-queue"]["image"]
assert queue["network"] == "none" and queue["method"] == rec["restored_queue"]["method"] == "frappe.ping"
assert queue["redis_restarted"] and queue["temporary_redis_removed"] and queue["original_rdb_unchanged"]
assert queue["first"]["response"] == "pong"
copy = read("res-current.json")
assert all(copy[k] == rec[k] for k in ("image","snapshot","cutoff","sizes"))
assert copy["checked"] > rec["cutoff"] + 900 and copy["deadlines_after_copy"] == [0,0]
assert copy["rejected"] == read("res-current.json", prior)["rejected"]
assert copy["original_unchanged"] and copy["copy_removed"]
assert set(queue["first"]["rejected"]) == {"trailing_data","method","site","duplicate"}
for stage, count in (("first",1), ("restart",0)):
    sample = queue[stage]
    assert sample["calls"] == count and sample["status"] == "finished"
    assert sample["pending"] == sample["intermediate"] == 0

failure = read("obs-timeout.json")
assert failure["image"] == image and failure["timeout_s"] == 45 and failure["assessment"] is None
assert failure["error"] == "subprocess.TimeoutExpired"
old = read("receiver.json", prior)["probes_sha256"]
cases = read("obs-fast-cases.json")
assert cases["probe_sha256"] == digest(root/"e1-outbox.py") and not cases["network"]
assert len(set(cases["passed"])) == 12
last = failure["failed_epoch"]
measured_archive = subprocess.check_output(
    ["git","show","40e9473b79e34951a09ee0fb2d1524ee69147c4b:work/frappe-adaptation-evidence/b01_archive.py"],
    cwd=root)
for name in ("expiry", "fast", "quiet"):
    data = read("obs-"+name+".json")
    assert data["image"] == image and data["project"] == rec["source"]
    assert data["revision"] == build["revision"] and data["prior"] == read("age.json", prior)
    assert data["started"] >= last and data["started"] > data["newest_part_epoch"]+900
    assert data["deadlines_before_and_after"] == [0, 0]
    probes = data["probes_sha256"]
    assert probes["e1-outbox.py"] == (old["e1-outbox.py"] if name=="expiry" else cases["probe_sha256"])
    assert probes["b01_archive.py"] == (sha256(measured_archive).hexdigest() if name=="quiet" else old["b01_archive.py"])
    assert probes["monitoring.py"] == build["controls_sha256"]["SAURES-CRM-frappe/gates/monitoring.py"]
    assert data["outbox_read_timeout_s"] == (90 if name=="expiry" else 45)
    assert 0 < data["outbox_read_ms"] < data["outbox_read_timeout_s"]*1000
    report, minutes, receiver = data["report"], data["minutes"], data["receiver"]
    last = report["window_epoch"]
    end = last//60*60
    assert [m["end"] for m in minutes] == list(range(end-240, end+1, 60))
    assert all(m["requests"] and not m["errors_5xx"] for m in minutes)
    assert report["transport_errors"] == report["messenger_outbox_age_s"] == 0
    assert data["health"]["worker_running"] and data["health"]["scheduler_running"]
    alerts = ["BACKUP_MISSING","BINLOG_MISSING"]
    if all(m["p95_ms"] > 1000 for m in minutes):
        alerts.append("LATENCY")
    assert report["assessment"] == dict(live=True, readiness="READY", operation="read", alerts=alerts)
    assert ("LATENCY" in alerts) == (name == "fast")
    assert receiver["disconnected"]["detected"] and receiver["replay"]
    for key in ("first","new_pair"):
        event = receiver[key]
        assert event["received"]["expired"] == alerts and event["acknowledged"] == 1 and not event["operator_notified"]
    print(name, sum(m["requests"] for m in minutes), report["latency_ms"], alerts)
inputs = (run / "util-inputs.sha256").read_text().splitlines()
assert len(inputs) == 153 and len({row.split("  ")[1] for row in inputs}) == 153
for row in inputs[:3]:
    checksum, name = row.split("  ")
    assert name.startswith("util-linux_2.42.4") and checksum+"  /inputs/"+name in signed
for row in inputs[3:]:
    checksum, name = row.split("  ")
    assert len(bytes.fromhex(checksum)) == 32 and Path(name).parent == Path("tools") and name.endswith(".deb")

tls = read("obs-tls.json")
assert tls["revision"] == "31c5e5cfc178a7584e7bb5778028a86996329465"
assert tls["monitoring_sha256"] == build["controls_sha256"]["SAURES-CRM-frappe/gates/monitoring.py"]
for name, days, alerts in (("expiring", 1, ["TLS_EXPIRING"]),
                           ("expired", -1, ["LIVENESS", "TLS_EXPIRING"]), ("renewed", 30, [])):
    trial = tls[name]
    delta = trial["not_after"] - trial["observed"]
    assert abs(delta - days*86400) < 60 and trial["verified"] is (days > 0)
    if days < 0:
        assert trial["verify_code"] == 10
    assert trial["assessment"] == dict(live=days > 0, readiness="READY" if days > 0 else "NOT_READY",
                                       operation="read", alerts=alerts)
print("Reproduction, recovery probe and monitoring evidence consistent. G-E1 OPEN.")
