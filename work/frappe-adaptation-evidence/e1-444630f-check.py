"""Offline consistency checks for the public B01 evidence from dda140a through ebb25f7."""
from hashlib import sha256
from pathlib import Path
import re
import runpy

if not __debug__:
    raise SystemExit("Assertions required")

HERE = Path(__file__).resolve().parent
NEW = HERE / "e1-444630f"
REV = "444630f1b3b7b11dc70555cec576687b1d1b6978"
EVIDENCE_REV = "4fc378ef2a2a0fc15d7d00504e38f787ef2a4c22"
IMAGE = "sha256:0c2725cf14f0a26208054f58b4e32f4e8011673a1f6ebe8ebb2ed9a0e4881710"
last = runpy.run_path(str(HERE / "e1-lastlog-check.py"))
OLD, read, git = last["NEW"], last["read"], last["git"]
verify = last["checks"]["previous"]["verify"]


def candidate(build, elf, ci):
    assert build["revision"] == ci["revision"] == REV
    assert build["tree"] == git("rev-parse", REV+"^{tree}").decode().strip()
    assert build["app_tree"] == git("rev-parse", REV+":SAURES-CRM-frappe/app/saures_crm").decode().strip()
    assert build["branch"] == "dev/frappe-crm" and build["review"] == "REVIEW_PENDING"
    assert all(build[k] is False for k in ("ci_attested", "promotion_allowed", "import_allowed"))
    assert build["prior_gate"] == read("build", OLD)["prior_gate"] and build["prior_gate"]["G-E1"] == "OPEN"
    assert set(ci) == {"revision", "run_id", "job_id", "attempt", "conclusion", "failed_test", "local_compose", "local_hashes"}
    assert (ci["run_id"], ci["job_id"], ci["attempt"]) == (52612899723, 162807456499, 1)
    assert ci["conclusion"] == "failure" and ci["failed_test"] == "test_environment.EnvironmentTest.test_isolation"
    assert len(ci["local_hashes"]) == 4 and all(re.fullmatch("[a-f0-9]{64}", h) for h in ci["local_hashes"].values())
    local = build["local_build"]
    assert local["image"] == IMAGE and local["tests"] == dict(passed=109, skipped=0)
    assert local["pip_check"] is True and local["site_started"] is False and build["ci_local"] == [38, 5, 12, 10, 9, 4]
    assert local["network"] == "none" and local["platform"] == "linux/amd64"
    assert elf == dict(read("elf", OLD), image=IMAGE)
    assert elf["sha256"] == build["pinned_packages"]["infra/xml-patches/" + elf["package"]]
    locks = git("show", REV+":SAURES-CRM-frappe/infra/debian-libs.lock").decode().splitlines()
    added = {"infra/debian-libs/"+name: digest for digest, name in map(str.split, locks)}
    assert len(added) == 5 and build["pinned_packages"] == {**read("build", OLD)["pinned_packages"], **added}
    return {Path(name).name.split("_")[0]: Path(name).name.split("_")[1] for name in added}


def findings(folder):
    rows = last["checks"]["rows"](folder)  # Includes the TSV header and SHA-256 checks.
    result = {row[:4]: row[4:] for row in rows}
    assert len(result) == len(rows) and all(len(row) == 6 for row in rows)
    return result


def security(scans, packages):
    previous = read("scans", OLD)
    assert scans["images"] == dict(previous["images"], app=IMAGE) and previous["images"]["app"] != IMAGE
    assert all(scans[k] == previous[k] for k in ("trivy", "scope", "db_updated_at"))
    before, after = findings(OLD), findings(NEW)
    gone = [list(key + before[key]) for key in sorted(before.keys()-after.keys())]
    assert not after.keys()-before.keys()
    assert gone == scans["removed_since_dda140a"] == [["python-pkg", "HIGH", "setuptools", "CVE-2025-47273", "70.3.0", "78.1.1"]]
    changes = []
    for key in sorted(after):
        assert before[key][1] == after[key][1]
        if before[key][0] != after[key][0]:
            assert after[key][0].split(":")[-1] == packages[key[2]]
            changes.append(dict(package=key[2], id=key[3], before=before[key][0], after=after[key][0]))
    assert changes == scans["version_changes"] and len(changes) == 10 and {v["package"] for v in changes} == packages.keys()
    assert [row[3] for row in after if row[1] == "CRITICAL"] == ["CVE-2026-6653"]
    assert len(after) == 73 and len({key[3] for key in after}) == 38
    assert set(scans["image"]) == {"app", "db", "cache"}
    for name, summary in scans["image"].items():
        assert re.fullmatch("[a-f0-9]{64}", summary["sha256"])
        assert (summary["critical"], summary["high"], summary["cves"]) == ((1, 72, 38) if name == "app" else (0, 0, 0))


def observations(data):
    image = read("scans", OLD)["images"]["app"]
    assert set(data) == {"previous", "same_container_ids", "backup", "binlog", "measurements", "interval_s",
                         "continuous", "restored_from_tail", "writes_paused", "checks", "status"}
    assert data["previous"] == "dda140a" and data["same_container_ids"] == 8
    assert data["continuous"] is data["restored_from_tail"] is False and data["writes_paused"] is True
    assert data["status"] == "PARTIAL" and data["checks"] == "during development"
    base, tail = data["backup"], data["binlog"]
    assert base["image"] == tail["image"] == image != IMAGE
    assert base["read_back"] is tail["read_back"] is True and base["binlog_archived"] is False
    assert base["sizes"] == dict(files=17662, rdb=10003, dump=396614) and base["source_return_s"] == 45.657
    assert (tail["segments"], tail["transactions"], tail["bytes"]) == (1, 30, 7324)
    start, cut = base["snapshot"], tail["cutoff"]
    assert start == tail["snapshot"] == 1798577124 and cut-start == data["interval_s"] == 716 > 300
    assert base["backup_due"] == tail["backup_due"] == start+900 and tail["binlog_due"] == cut+900
    probes = data["measurements"]
    phases = ("before", "backup", "tail", "expired")
    assert set(probes) == set(phases)
    before, backup, journal, expired = [probes[p]["now"] for p in phases]
    assert read("expiry", OLD)["probes"][-1]["now"] < before < start < backup < cut < journal < start+900 < expired < cut+900
    for phase in phases:
        probe = probes[phase]
        now = probe["now"]
        remaining = [start+900-now if start <= now < start+900 else None,
                     cut+900-now if cut <= now < start+900 else None]
        alerts = [key for key, seconds in zip(("BACKUP_MISSING", "BINLOG_MISSING"), remaining) if seconds is None]
        assert probe["image"] == image and probe["operator_notified"] is False
        assert [probe["backup_remaining_s"], probe["binlog_remaining_s"]] == remaining and probe["alerts"] == alerts
        assert probe["qa"] == dict(transport="private Unix socketpair / datagram", acknowledged=1,
                                   alert_frames=int(bool(alerts)), operator_notified=False, received={"freshness": alerts})


def successors():
    parent = REV
    for name, revision, run, tests in (
        ("follow-up", "de500d10e13e41e912dbb3641596f70acfda90ae", 52617963708, [38, 5, 13, 10, 9, 4]),
        ("gateway", "ebb25f77734bc4f5dabe1329bcf77c0c2942235e", 52628720036, [38, 10, 14, 10, 9, 4, 8]),
    ):
        report = read(name, NEW)
        assert report["revision"] == revision and report["run_id"] == run and report["attempt"] == 1
        assert git("rev-parse", revision+"^", revision+"^{tree}").decode().splitlines() == [parent, report["tree"]]
        assert report["conclusion"] == "success" and report["local_tests"] == tests
        assert set(report["sha256"]) == set(read("ci", NEW)["local_hashes"])
        assert all(re.fullmatch("[a-f0-9]{64}", h) for h in report["sha256"].values())
        assert report["prior"] == "GATE_PASS_TECH" and report["status"] == "OPEN"
        assert report["blockers"] == ["E1-B01", "E1-CI", "E1-REVIEW", "E1-TEST"]
        assert report["external_e1_approval"] is False
        parent = revision
    assert report["ci_attested"] is False and report["review"] == "REVIEW_PENDING"
    local = report["local_build"]
    assert local["image"] == "sha256:adec5519565d0e0fbc51fc07ef647ec72c297bd8df77b071092c02e6df1e17cd"
    assert local["network"] == "none" and local["pip_check"] is True and report["input_count"] == 215
    assert local["tests"] == {"passed": 117, "skipped": 0}
    assert local["versions"] == read("build", NEW)["local_build"]["versions"]
    verified = read("gateway-scans", NEW)
    earlier = read("scans", NEW)
    assert verified["revision"] == report["revision"]
    assert verified["images"] == dict(earlier["images"], app=local["image"])
    for key in ("trivy", "scope", "db_updated_at", "tsv_sha256"):
        assert verified[key] == earlier[key]
    assert set(verified["image"]) == set(verified["images"])
    for name, result in verified["image"].items():
        assert re.fullmatch("[a-f0-9]{64}", result["sha256"])
        assert result == dict(earlier["image"][name], sha256=result["sha256"])
    previous = read("connector", NEW)
    assert previous["previous_image"] == read("scans", OLD)["images"]["app"]
    assert previous["gateway_observed"] is True and previous["counts"]["gateway_id"] == 1
    assert previous["authorization_tested"] is False
    probe, http = report["connector"], report["http"]
    assert report["services"] == 8 and probe["scope"] == previous["scope"]
    assert probe["gateway_observed"] is probe["gateway_configured"] is False
    assert probe["counts"] == dict.fromkeys(previous["counts"], 0) and len(probe["counts"]) == 6
    overrides = probe["hooks"]["denial_overrides"]
    assert overrides == dict.fromkeys(
        ["crm.api.connector." + suffix for suffix in ("return_to_connector", "continue_to_connector")]
        + ["frappe.integrations.oauth2." + suffix for suffix in
           ("authorize", "approve", "get_token", "register_client", "openid_profile", "introspect_token")], True)
    assert probe["hooks"]["guards"] == dict(before_request=True, before_migrate=True, oauth_client_validate=True)
    assert http["image"] == local["image"] and http["revision"] == report["revision"]
    assert http["probe_time"] == probe["observed_at"] and http["location"] is False
    assert probe["security_verdict"] is http["security_verdict"] is None
    assert probe["authorization_tested"] is http["authorization_tested"] is False
    assert http["status"] == {"ping": 200, "continue": 403, "return": 403, "discovery": 403}
    live, obs = read("live", NEW), read("live-obs", NEW)
    assert live["revision"] == report["revision"] and live["image"] == obs["image"] == local["image"]
    assert live["linked"] == dict(read("elf", NEW), image=local["image"])
    assert set(live["service_ids_sha256"]) == {"backend", "frontend", "scheduler", "worker", "websocket",
                                              "db", "redis-cache", "redis-queue"}
    assert len(set(live["service_ids_sha256"].values())) == 8
    assert live["browser"] == dict(tls_login=True, failed=[],
        passed="max records files create invite existing remove deals acl".split(),
        invitation=dict(before=0, http=200, after=1, external_delivery_tested=False))
    assert obs["tls"] == dict(tls="TLSv1.3", expires=1801176413, wrong_name="rejected",
                              untrusted="rejected", plaintext=400, websocket=101)
    assert obs["ping_status"] == 200 and obs["health"]["queue"] == obs["health"]["cache"] == "PONG"
    assert obs["health"]["worker_running"] and obs["health"]["scheduler_running"]
    assert [m["end"] for m in obs["minutes"]] == list(range(1798585320, 1798585561, 60))
    assert sum(m["requests"] for m in obs["minutes"]) == 50 and not any(m["errors_5xx"] for m in obs["minutes"])
    assert obs["report"]["transport_errors"] == obs["report"]["invalid_replies"] == 0
    assert obs["report"]["latency_ms"] == dict(p50=1320, p95=3347, p99=5460)
    assert obs["qa_replay"]["acknowledged"] == 1 and obs["qa_replay"]["operator_notified"] is False
    assert obs["report"]["assessment"]["alerts"] == obs["qa_replay"]["received"]["b01"] == [
        "BACKUP_MISSING", "BINLOG_MISSING", "LATENCY"]
    backups = read("live-res", NEW)
    assert backups["image"] == live["image"] and backups["revision"] == live["revision"]
    assert backups["tls"] == obs["tls"] and backups["ping"] == 200
    assert all(backups[k] is False for k in ("continuous", "restored_from_tail", "remote_storage", "operator_notified"))
    assert len(backups["attempts"]) == 2
    prior_cutoff = 0
    for item, (start, pause, lag, age, count) in zip(backups["attempts"], (
            (1798585739, 95.853, 309, 317, 13), (1798586112, 55.535, 107, 123, 3))):
        base, tail = item["backup"], item["binlog"]
        assert item["same_container_ids"] == 8 and item["pending_after_restart"] == 1
        assert item["oauth_and_tls_rechecked_at"] > start and base["source_return_s"] == pause
        assert base["read_back"] is tail["read_back"] is True and base["binlog_archived"] is False
        assert tail["segments"] == 1 and tail["transactions"] == count
        assert base["snapshot"] == tail["snapshot"] == start
        assert tail["cutoff"]-start == item["cutoff_after_s"] == lag
        assert base["backup_due"] == tail["backup_due"] == start+900
        assert tail["binlog_due"] == tail["cutoff"]+900
        probes = item["measurements"]
        assert probes["before"]["now"] < start <= probes["backup"]["now"] < start+lag <= probes["tail"]["now"]
        assert probes["tail"]["now"]-start == item["confirmed_by_s"] == age
        assert probes["backup"]["binlog_due"] == prior_cutoff
        assert probes["tail"]["binlog_due"] == tail["binlog_due"]
        for probe in probes.values():
            alerts = [k.upper()+"_MISSING" for k in ("backup", "binlog") if probe[k+"_due"] <= probe["now"]]
            assert alerts == probe["alerts"] == probe["qa"]["received"]["freshness"]
            assert probe["qa"]["acknowledged"] == 1 and probe["qa"]["operator_notified"] is False
        prior_cutoff = tail["binlog_due"]
    assert len(live["scripts"]) == 7 and len(backups["checked_files"]) == 4
    after = read("live-return", NEW)
    assert after["image"] == live["image"] and after["tls"] == obs["tls"]
    assert after["script_sha256"] == obs["script_sha256"] == backups["checked_files"]["pre-stage11-obs.py"]
    assert after["ping_status"] == 200 and after["report"]["operator_notified"] is False
    assert [m["end"] for m in after["minutes"]] == list(range(1798586400, 1798586641, 60))
    assert after["report"]["window_epoch"] < backups["attempts"][1]["backup"]["backup_due"]
    assert after["qa_replay"]["received"]["b01"] == after["report"]["assessment"]["alerts"]
    assert after["qa_replay"]["acknowledged"] == 1 and after["qa_replay"]["operator_notified"] is False
    assert after["report"]["assessment"] == dict(live=True, readiness="READY", alerts=[], operation="read")
    assert after["report"]["latency_ms"] == dict(p50=156, p95=769, p99=1332)
    assert sum(m["requests"] for m in after["minutes"]) == 60 and not any(m["errors_5xx"] for m in after["minutes"])
    assert after["report"]["transport_errors"] == after["report"]["invalid_replies"] == 0
    for group in (live["scripts"], backups["checked_files"]):
        for name, digest in group.items():
            assert name == Path(name).name
            original = git("show", EVIDENCE_REV + ":work/frappe-adaptation-evidence/" + name)
            assert sha256(original).hexdigest() == digest, name


def experiments():
    abi = read("abi", NEW)
    assert abi["original_image"] == IMAGE and abi["adopted"] is abi["full_scan_completed"] is False
    assert (abi["critical"], abi["high"], abi["same_source_rows"], len(abi["xml_rows"])) == (1, 71, 72, 7)
    util = read("util", NEW)
    assert util["first"]["guest_exit"] == 1 and util["first"]["space_errors"] == 997
    assert util["capacity"]["before"]["free_inodes"] < util["capacity"]["paths"] < util["capacity"]["after"]["free_inodes"]
    assert util["repeat"]["docker_exit"] == 255 and util["repeat"]["guest_exit"] is None
    assert util["repeat"]["scripts_started"] == 161 and util["repeat"]["space_errors"] == 0
    assert util["resumed"]["corrected_initrd_sha256"] == "d97bf2ecefde86e56129ca8e305a35d788684b5079be004c2335b02f17136a0c"
    assert util["resumed"]["guest_exit"] is None and util["resumed"]["observed_failure"]["exit"] == 124


def check():
    verify(OLD)
    assert read("build", OLD)["revision"] == last["REV"]
    manifest = NEW / "checksums.sha256"
    assert not NEW.is_symlink() and not any(p.is_symlink() for p in NEW.iterdir())
    assert manifest.is_file()
    verify(NEW)
    packages = candidate(*(read(name, NEW) for name in ("build", "elf", "ci")))
    security(read("scans", NEW), packages)
    observations(read("freshness", NEW))
    successors()
    experiments()


if __name__ == "__main__":
    check()
    print("B01 ebb25f7 consistent, CI success, 1 CRITICAL / 72 HIGH, RES/OBS PARTIAL, G-E1 OPEN")
