"""Reconcile the dda140a candidate, previous image and the independent B01 observations."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys

if not __debug__:
    raise SystemExit("Assertions required")

HERE = Path(__file__).resolve().parent
NEW = HERE / "e1-dda140a"
OLD = HERE / "e1-cead0f9"
REV = "dda140a1c5e981e628747d3358a3890bbf9aac0d"
checks = runpy.run_path(str(HERE / "e1-x11-check.py"))
git = checks["previous"]["git"]


def read(name, folder=NEW):
    return json.loads((folder / (name + ".json")).read_bytes())


def security(raw=None):
    for directory in (OLD, NEW):
        checks["previous"]["verify"](directory)
    build, ci, elf, scans = map(read, ("build", "github", "elf", "scans"))
    assert REV == build["revision"] == ci["revision"]
    assert build["tree"] == ci["tree"] == git("rev-parse", REV + "^{tree}").decode().strip()
    assert build["app_tree"] == git("rev-parse", REV + ":SAURES-CRM-frappe/app/saures_crm").decode().strip()
    assert ci["attempt"] == 1 and ci["run_id"] == 52598881323 and len(ci["sha256"]) == 4
    assert build["review"] == "REVIEW_PENDING" and not build["promotion_allowed"]
    assert build["local_build"]["tests"] == {"passed": 109, "skipped": 0}
    assert build["local_build"]["pip_check"] and sum(build["ci_local"]) == 77
    assert len(build["pinned_packages"]) == 26
    assert build["pinned_packages"] == read("build", OLD)["pinned_packages"]
    image = build["local_build"]["image"]
    previous = read("scans", OLD)
    assert previous["images"]["app"] != image == scans["images"]["app"] == elf["image"]
    assert build["pinned_packages"]["infra/xml-patches/" + elf["package"]] == elf["sha256"]
    assert elf["extracted_sha256"] == elf["libxml2_sha256"] == read("elf", OLD)["libxml2_sha256"]
    assert elf["protected_login"] and elf["consumer"] == "libLLVM.so.19.1"
    assert all(scans[k] == previous[k] for k in ("scope", "trivy", "db_updated_at"))
    before, after = map(checks["rows"], (OLD, NEW))
    removed = [tuple(r) for r in scans["removed_since_cead0f9"]]
    assert len(after) == 74 and sorted(removed + after) == before
    assert {r[2] for r in removed} == {"liblastlog2-2"}
    assert {r[3] for r in removed} == {"CVE-2026-" + n for n in ("76642", "78408", "78409", "78410")}
    assert {r[3] for r in before} == {r[3] for r in after} and len({r[3] for r in after}) == 39
    assert [r[3] for r in after if r[1] == "CRITICAL"] == ["CVE-2026-6653"]
    assert sum(r[1] == "HIGH" for r in after) == 73
    assert set(scans["images"]) == set(scans["image"]) == {"app", "db", "cache"}
    for service, ident in scans["images"].items():
        rows = after if service == "app" else []
        if not rows:
            assert ident == previous["images"][service]
        meta = scans["image"][service]
        assert meta["critical"] == sum(r[1] == "CRITICAL" for r in rows)
        assert meta["high"] == sum(r[1] == "HIGH" for r in rows)
        assert meta["cves"] == len({r[3] for r in rows})
        if raw:
            blob = (raw / (service + "-scan.json")).read_bytes()
            assert sha256(blob).hexdigest() == meta["sha256"]
            report = json.loads(blob)
            assert report["ArtifactID"] == report["Metadata"]["ImageID"] == ident
            assert sorted((r["Type"], v["Severity"], v["PkgName"], v["VulnerabilityID"],
                           v["InstalledVersion"], v.get("FixedVersion") or "-")
                          for r in report["Results"] for v in r.get("Vulnerabilities", [])) == rows
    return scans["images"]


def dependencies(raw, table):
    values, linked = raw.split("END PKGS\n")
    installed = {}
    consumers = {}
    for line in values.splitlines():
        name, version, essential, protected, deps, pre = line.split("\t")
        assert name not in installed
        installed[name] = version, essential, protected
        for key, field in (("Pre-Depends", pre), ("Depends", deps)):
            # Ignore alternatives, only report direct mandatory package names.
            for item in field.split(","):
                if item.strip() and "|" not in item:
                    target = item.split()[0].split(":")[0]
                    consumers.setdefault(target, []).append((key, name))
    assert len(installed) == 261 and "liblastlog2-2" not in installed
    assert "_curses.cpython-" in linked and "libncursesw.so.6 => /lib/" in linked
    lines = ["Package\tInstalled\tConstraint\tExample"]
    for name, version in sorted({(r[2], r[4]) for r in table if r[0] == "debian"}):
        current, essential, protected = installed[name]
        assert current == version
        if essential == "yes":
            key, consumer = "Essential", "-"
        elif protected == "yes":
            key, consumer = "Protected", "-"
        elif name == "libncursesw6":
            key, consumer = "ldd", "CPython _curses"
        else:
            key, consumer = min(consumers[name], key=lambda item: item[0] != "Pre-Depends")
        lines.append("\t".join((name, current, key, consumer)))
    return "\n".join(lines) + "\n"


def inspect_inputs(images, raw):
    vendor, util = map(read, ("vendor", "util"))
    assert vendor["image"] == images["app"] and vendor["security_verdict"] is None
    assert vendor["stdout"][-1] == "Total 9 tests, no errors"
    assert vendor["probe_sha256"] + "  ./testrecurse" in vendor["stdout"]
    assert read("elf")["libxml2_sha256"] + "  /lib/x86_64-linux-gnu/libxml2.so.2" in vendor["stdout"]
    assert vendor["archive_sha256"] == "60d74a257d1ccec0475e749cba2f21559e48139efba6ff28224357c7c798dfee"
    assert util["status"] == "RUNNING" and util["terminal_result"] is None
    assert 0 < util["distinct_scripts_seen"] <= util["total_scripts"] == 368
    assert util["inputs"]["/data/clean.cpio.gz"] == "bd4e5816794dfeff2ba90944e4622b12a6ebceb1ee193c4c0e2811a679ca1337"
    table = checks["rows"](NEW)
    deps = (NEW / "dependencies.tsv").read_text()
    packages = [tuple(row.split("\t")[:2]) for row in deps.splitlines()[1:]]
    assert len(packages) == 35 and packages == sorted({(r[2], r[4]) for r in table if r[0] == "debian"})
    if raw:
        assert dependencies((raw / "dep.log").read_text(), table) == deps
        for name, expected in read("github")["sha256"].items():
            assert Path(name).name == name
            assert sha256((raw / "checks" / name).read_bytes()).hexdigest() == expected
        assert sha256((raw / "build.json").read_bytes()).hexdigest() == read("build")["build_report_sha256"]
        assert (raw / "vendor.log").read_text().splitlines() == vendor["stdout"]
        prefix = (raw / "util-partial.log").read_bytes()[:util["prefix_bytes"]]
        assert sha256(prefix).hexdigest() == util["prefix_sha256"]


def site(images):
    runtime, ui, save, recovery, queue = map(read, ("runtime", "ui", "save", "recovery", "queue"))
    assert images["app"] == runtime["image"] == recovery["image"] == queue["image"] == ui["image"]
    assert images["cache"] == queue["redis_image"] == save["image"]
    assert runtime["project"] == ui["project"] == recovery["source"] != recovery["target"]
    assert set(runtime["app"]) == {"frontend", "worker", "scheduler", "backend", "websocket"}
    for proc in runtime["app"].values():
        assert proc["CapEff"] == proc["CapBnd"] == "0" * 16
        assert proc["NoNewPrivs"] == "1" and proc["Seccomp"] == "2" and proc["x11"] is False
    assert ui["first"]["failure"] and "acl" in ui["first"]["passed"]
    assert ui["fresh_address"]["passed"] == ["TLS", "create", "invite", "invitePending"]
    assert ui["fresh_address"]["invite_http"] == 200 and not ui["email_delivery_tested"]
    assert save["stale_dump_present"] and not save["read_after_error"] and save["reloaded_after_nosave"] == "second"
    assert recovery["unchanged_source_ids"] and recovery["services_restarted"]
    assert recovery["queue_drained_after_copy_stopped"] and recovery["corrupt_rejected"]
    assert recovery["pitr_rows"] == [1, 2] and len(recovery["matched"]) == 24
    assert recovery["matched"]["CRM Invitation"] == 2 and recovery["matched"]["decoded_audio"] == 1
    assert set(recovery["sizes"]) == {"dump", "rdb", "binlog", "files"} and min(recovery["sizes"].values()) > 0
    assert recovery["snapshot"] == queue["snapshot"] <= recovery["cutoff"] == queue["cutoff"]
    assert recovery["restored_queue"] == dict(method="frappe.ping", pending=1, consumers=0)
    assert queue["network"] == "none" and queue["redis_restarted"] and queue["original_rdb_unchanged"]
    assert queue["first"]["calls"] == 1 and queue["restart"]["calls"] == 0
    assert queue["first"]["status"] == queue["restart"]["status"] == "finished"
    return runtime["project"]


def monitoring(images, project):
    obs = read("obs")
    report, health = obs["report"], obs["health"]
    assert obs["ping"]["image"] == images["app"] and obs["ping"]["project"] == project
    assert obs["ping"]["ping_status"] == 200 and obs["tls"]["wrong_name"] == obs["tls"]["untrusted"] == "rejected"
    assert health["queue"] == health["cache"] == "PONG" and health["mysql"].startswith("11.8.10-MariaDB-")
    assert health["scheduler_running"] and health["worker_running"] and health["worker_jobs_ok"] > 0
    assert health["scheduled_log_entries"] > 0 and not report["operator_notified"]
    end = report["window_epoch"] // 60 * 60
    assert [m["end"] for m in obs["minutes"]] == list(range(end - 240, end + 1, 60))
    assert all(m["requests"] > 0 and not m["errors_5xx"] for m in obs["minutes"])
    assert not report["transport_errors"] and not report["invalid_replies"]
    assert len(report["docker_stats_snapshot"]) == 8 and obs["qa"].get("operator_notified") is False
    assert obs["qa"]["acknowledged"] == 1 and obs["qa"]["received"]["live_window"] == report["assessment"]["alerts"]
    expiry, recovery = read("expiry"), read("recovery")
    assert expiry["image"] == images["app"] and expiry["project"] == project
    assert expiry["archive_readable"] and expiry["followup_ping"] == 200
    assert not expiry["measured_alert_delivery"]
    start, cutoff = recovery["snapshot"], recovery["cutoff"]
    assert (start, cutoff) == (expiry["snapshot"], expiry["cutoff"])
    first, second = expiry["probes"]
    assert report["window_epoch"] < start + 900 < first["now"] < cutoff + 900 < second["now"]
    for probe in (first, second):
        assert probe["backup_due"] == probe["binlog_due"] == 0
        assert probe["age_seconds"] == probe["now"] - start
        assert probe["binlog_age_seconds"] == probe["now"] - cutoff


def check(raw=None):
    images = security(raw)
    inspect_inputs(images, raw)
    project = site(images)
    after = read("ui")["after_return"]
    assert after["passed"] == ["TLS", "invitePending", "cursorAccess", "restart", "restoredFiles"]
    assert after["revoked_status"] == 403 and after["revoked_error"] == "PermissionError" and not after["leaked_events"]
    assert after["authorized_event_count"] == 37
    monitoring(images, project)


if __name__ == "__main__":
    if len(sys.argv) > 2:
        raise SystemExit("Optional argument: directory with private original reports")
    check(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
    print("dda140a evidence consistent, SEC-01 FAIL, RES-02 / OBS-01 PARTIAL, G-E1 OPEN")
