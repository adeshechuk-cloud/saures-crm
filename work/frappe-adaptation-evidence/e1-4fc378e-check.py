"""Check public evidence and, when supplied, the original private local inputs."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import runpy
import subprocess
import sys

if not __debug__:
    raise SystemExit("Use Python without -O")
here = Path(__file__).resolve().parent
folder = here / "e1-4fc378e"
old = here / "e1-444630f"


def digest(path):
    assert path.is_file() and not path.is_symlink()
    return sha256(path.read_bytes()).hexdigest()


def load(name, root=folder):
    return json.loads((root / (name + ".json")).read_bytes())


def manifest():
    index = folder / "checksums.sha256"
    assert digest(index) == "b5c7efd54c8b2d1dd863c0bfa1b5ab37be55a3f072a3ffd97e9a61b9db7f2f7e"
    contents = index.read_text().splitlines()
    revision = "4fd3321f3683a998789c1628eb8aa977888787b4"
    archived = {"e1-4fc378e-check.py", "pre-stage11-obs.py", "pre-stage11-recovery.py",
                "e1-obs-partial-test.py", "e1-colcrt-4fc378e.sh", "e1-pty-4fc378e.py"}
    paths = set()
    for row in contents:
        key, filename = row.split("  ")
        path = here / filename
        assert path.parent in (here, folder) and path not in paths, filename
        if filename in archived:
            blob = revision + ":work/frappe-adaptation-evidence/" + filename
            actual = sha256(subprocess.check_output(["git", "show", blob], cwd=here)).hexdigest()
        else:
            actual = digest(path)
        assert actual == key, filename
        paths.add(path)
    assert paths.issuperset(folder.glob("*.json"))
    return len(paths)


def check():
    ref, live, elf = (load(name, old) for name in ("gateway-scans", "live", "elf"))
    data, trial = load("observed"), load("client")
    assert data["workspace_base"] == trial["revision"] == "4fc378ef2a2a0fc15d7d00504e38f787ef2a4c22"
    assert data["image"] == live["image"] == trial["baseline_image"] == ref["images"]["app"]
    assert data["image_revision"] == trial["baseline_revision"] == ref["revision"]
    keys = data["source_sha256"]
    assert keys["reference_inventory"] == keys["inventory"] == keys["after"]
    for name in ("live", "elf"):
        assert keys["reference_" + name] == digest(old / (name + ".json"))
    status = data["b01"]
    assert status["libxml2_sha256"] == elf["libxml2_sha256"] == elf["extracted_sha256"]
    assert status["process_xml_hash_matches"] == status["app_processes"] == len(live["app"]) == 5
    assert status["service_ids_matched"] == len(live["service_ids_sha256"]) == 8
    assert status["xml_log_match"] and not status["display_verified"]
    assert status["reference_linked_fields_match_except_image"]
    assert status["binary_states_matched"] == 11 and (status["absent"],status["present"]) == (9,2)
    assert not status["reference_elf_same_image"] and elf["image"] != live["image"]
    assert all(status[name] == 5 for name in ("cap_eff_zero","cap_bnd_zero","no_new_privs","seccomp_filter","utf8"))
    util = load("util")
    assert util["workspace_base"] == trial["revision"] and util["image"] == data["image"]
    full = util["full"]
    assert full["scripts"] == 368 and full["exit"] == 1 and full["hang1_exit"] == 124
    assert set(full["failed"]) == {"colcrt/regressions", "script/options"} and full["options_lines"] == [7, 9]
    short = util["colcrt"]
    assert short["jobs"] == [2,1] and short["passed"] == [7,7] and short["total"] == 14 and short["check_exit"] == 0
    for key, started in (("tcg", []), ("tcg_short", [2])):
        r = util[key]
        assert r["started_jobs"] == started and not r["completed_jobs"] and r["check_exit"] == 1
        assert r["subtests"] == 0
    assert trial["baseline_full"] == {"critical": 1, "high": 72, "cves": 38}
    assert trial["baseline_debian"] == {"critical": 1, "high": 71, "cves": 37, "packages": 261}
    assert trial["trial_debian"] == {"critical": 1, "high": 68, "cves": 37, "packages": 256}
    assert trial["unchanged_packages"] == 255 and not trial["added_rows"]
    assert trial["scope"] == "debian_metadata_trial_only"
    assert trial["retained_row"][:3] == ["perl-base", "HIGH", "CVE-2026-9538"]
    assert Counter(tuple(r[:3]) for r in trial["removed_rows"]) == Counter(
        (pkg, "HIGH", "CVE-2026-9538") for pkg in ("libperl5.40", "perl", "perl-modules-5.40"))
    assert trial["untested_in_trial"] == [["python-pkg", "pdfkit", "HIGH", "CVE-2025-26240"]]
    backup = data["backup"]
    assert backup["status"] == "preflight_aborted" and not (backup["pause_reached"] or backup["receipt"])
    assert backup["step"] == "CHECK" and backup["failure"] == "TimeoutExpired"
    assert 0 < backup["command_timeout_s"] <= backup["check_timeout_s"] == 45
    attempts = data["observations"]
    assert [a["failure"] for a in attempts] == ["TimeoutError","Blocked","ValueError","Blocked"]
    assert all(a["observed"] < b["observed"] for a,b in zip(attempts,attempts[1:]))
    assert [a["attempt"] for a in attempts] == [1, 2, 3, 4]
    for a in attempts:
        assert not a["complete_window"] and not a["operator_notified"]
        assert a["assessment"] == {"readiness": "NOT_READY", "alerts": ["PROBE_FAILED"]}
    assert [a["attempt"] for a in attempts if "tls" in a] == [1,3]
    assert [a["attempt"] for a in attempts if "services" in a or "ping_status" in a] == [3]
    late = attempts[2]
    assert late["services"] == dict(db=True, queue=True, cache=True, worker_running=True, scheduler_running=True,
                                    worker_jobs_ok=21, scheduled_log_entries=21)
    assert late["ping_status"] == 200 and late["warmup_ms"] == 26394
    assert attempts[0]["tls"] == late["tls"] and late["tls"]["websocket"] == 101
    assert len(late["minutes"]) == 5 and sum(m["requests"] for m in late["minutes"]) == late["requests"] == 49
    assert all(b["end"] - a["end"] == 60 for a,b in zip(late["minutes"],late["minutes"][1:]))
    assert all(m["requests"] > 0 and m["errors_5xx"] == 0 for m in late["minutes"])
    assert late["observed"] - late["minutes"][-1]["end"] == late["reported_after_last_minute_s"] == 63
    assert all(n == 0 for n in (late["errors_5xx"], late["invalid_replies"], late["transport_errors"]))
    assert late["latency_ms"] == {"p50": 1180, "p95": 2853, "p99": 6388}
    parallel = load("parallel")
    assert parallel["attempt"] == 5 and parallel["observed"] > attempts[-1]["observed"]
    assert parallel["failure"] == "TimeoutError" and not parallel["complete_window"]
    assert parallel["assessment"] == {"readiness":"NOT_READY","alerts":["PROBE_FAILED"]}
    assert parallel["reported_after_last_minute_s"] == 30
    assert parallel["ping_status"] == 200 and parallel["tls"] == late["tls"]
    assert parallel["requests"] == sum(m["requests"] for m in parallel["minutes"]) == 45
    assert parallel["latency_ms"] == dict(p50=1115, p95=7067, p99=16572)
    assert [m["end"] for m in parallel["minutes"]] == list(range(1798608840,1798609081,60))
    assert sum(m["errors_5xx"] for m in parallel["minutes"]) == parallel["errors_5xx"] == 0
    pings = load("ping")
    assert pings["image"] == data["image"] and pings["scope"] == "B01 HTTPS ping only"
    assert [(r["status"],r["ms"]) for r in pings["samples"]] == [(200,15894),(200,7909),(200,1350)]
    assert all(r["epoch"] > parallel["observed"] for r in pings["samples"])
    final = load("last-status")
    assert final["image"] == data["image"] and final["desktop_status"] == "stopped"
    assert final["available"] is False and final["docker_running"] is False
    assert [s["error"] for s in final["samples"]] == ["ConnectionResetError","ConnectionRefusedError"]
    assert final["samples"][0]["epoch"] > pings["samples"][-1]["epoch"]
    if len(sys.argv) == 3:
        gateway, fresh = map(Path, sys.argv[1:])
        assert keys["reference_inventory"] == digest(gateway / "site.json")
        assert final["probe_sha256"] == digest(fresh / "after-stop.json")
        assert load("after-stop", fresh)["samples"] == final["samples"]
        assert digest(fresh / "ping-final.json") == digest(folder / "ping.json")
        assert load("current5", fresh) == dict(current=False, operator_notified=False, reason="incomplete",
                                              assessment=parallel["assessment"])
        for name, filename in (("inventory","site.json"), ("after","after.json"),
                               ("runtime","runtime.json"), ("xml","xml.log")):
            assert keys[name] == digest(fresh / filename)
        for entry, name in zip([*attempts, parallel], ("obs", "obs2", "obs3", "obs4", "obs5"), strict=True):
            log = fresh / (name + ".log")
            assert entry["sha256"] == digest(log)
            *lines, report = [json.loads(line) for line in log.read_text().splitlines()]
            assert report["image"] == data["image"]
            for key in ("observed", "failure", "complete_window", "operator_notified", "assessment"):
                assert report[key] == entry[key]
            assert [r for r in lines if "tls" in r] == ([entry["tls"]] if "tls" in entry else [])
            pings = [(r["ping_status"], r["warmup_ms"]) for r in lines if "ping_status" in r]
            assert pings == ([(entry["ping_status"], entry["warmup_ms"])] if "ping_status" in entry else [])
            if "services" in entry:
                measured, = [r for r in lines if "mysql" in r]
                svc = entry["services"]
                assert measured["mysql"] == "11.8.10-MariaDB-ubu2404-log\t1\t1\t0"
                assert measured["cache"] == measured["queue"] == "PONG"
                for key in ("worker_running", "scheduler_running", "worker_jobs_ok", "scheduled_log_entries"):
                    assert measured[key] == svc[key]
            if "minutes" in entry:
                for key in ("transport_errors", "invalid_replies", "latency_ms", "minutes"):
                    assert entry[key] == report[key]
                assert entry["minutes"] == [v for v in lines if "end" in v]
        for name in ("util-end.log", "colcrt.log", "colcrt-tcg.log", "tcg-short.log"):
            assert util["source_sha256"][name] == digest(fresh / name)
        services = load("runtime", fresh)["app"]
        assert services.keys() == live["app"].keys()
        for service in services.values():
            assert service["libxml2_sha256"] == status["libxml2_sha256"]
            assert service["CapEff"] == service["CapBnd"] == "0"*16
            assert (service["NoNewPrivs"], service["Seccomp"], service["locale"]) == ("1","2","UTF-8")
        ids = load("after", fresh)["containers"]
        assert {k:sha256(v.encode()).hexdigest() for k,v in ids.items()} == live["service_ids_sha256"]
        assert backup["stdout_sha256"] == digest(fresh / "backup.log")
        assert backup["stderr_sha256"] == digest(fresh / "backup.err")
        compare = runpy.run_path(str(here / "e1-client-compare.py"))
        assert json.loads(json.dumps(compare["compare"](gateway, fresh / "trial-2"))) == trial
    elif len(sys.argv) != 1:
        raise SystemExit("Provide both the gateway and the new evidence directory, or neither")
    print(json.dumps(dict(verified_files=manifest(), private=len(sys.argv)==3, gate="OPEN",
                          image=data["image"], deployed=trial["baseline_full"])))


if __name__ == "__main__":
    check()
