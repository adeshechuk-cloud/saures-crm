"""Cross-check archived B01 observations offline from a checkout with both Git commits."""
import csv
from hashlib import sha256
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
FIRST = "55dd8d583082021dcfe1bde7dcf34275ebaf6120"
LAST = "392cc37709076b62207fa493c60371e9266541cd"
if not __debug__:
    raise SystemExit("Assertions required")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=REPO)


def verify(folder):
    expected = {}
    for line in (folder / "checksums.sha256").read_text().splitlines():
        digest, name = line.split()
        assert name == Path(name).name and name not in expected
        expected[name] = digest
    assert set(expected) == {p.name for p in folder.iterdir()} - {"checksums.sha256"}
    for name, digest in expected.items():
        path = folder / name
        assert not path.is_symlink() and sha256(path.read_bytes()).hexdigest() == digest


def check(rev, earlier):
    folder = HERE / ("e1-" + rev[:7])
    verify(folder)

    def report(key):
        return json.loads((folder / (key + ".json")).read_bytes())

    build, ci, runtime, scans = map(report, ("build", "github", "runtime", "scans"))
    assert rev == build["revision"] == ci["revision"]
    assert git("rev-parse", rev + "^{tree}").decode().strip() == ci["tree"] == build["tree"]
    assert len(ci["sha256"]) == 4 and sum(build["ci_local"]) == 74
    assert build["prior_gate"]["G-E0-FOUNDATION"] == "GATE_PASS_TECH"
    assert build["review"] == "REVIEW_PENDING" and not build["promotion_allowed"]
    local = build["local_build"]
    assert local["tests"] == {"passed": 109, "skipped": 0} and local["pip_check"]
    assert local["image"] == runtime["image"] == scans["images"]["app"]
    assert len(runtime["app"]) == 5 and len(runtime["storage"]) == 3
    inventory = report("inventory")
    start = inventory["start"]
    assert start == inventory["after"]
    assert start["image"] == runtime["image"] and start["project"] == runtime["project"]
    assert start["services"] == sorted([*runtime["app"], *runtime["storage"]])
    assert len(bytes.fromhex(start["inventory_sha256"])) == 32
    for name, image in runtime["storage"].items():
        assert image == scans["images"]["db" if name == "db" else "cache"]
    for service in runtime["app"].values():
        assert service["NoNewPrivs"] == "1" and service["Seccomp"] == "2"
        assert int(service["CapEff"], 16) == int(service["CapBnd"], 16) == 0
    pin, package = git("show", rev + ":SAURES-CRM-frappe/infra/expat-patches.lock").decode().split()
    assert build["pinned_packages"]["infra/expat-patches/" + package] == pin
    elf = runtime["elf"]
    assert package == "libexpat1_" + elf["package"] + "_amd64.deb"
    assert elf["version"] == "expat_2.11.0" and elf["sha256"] == elf["extracted_sha256"]
    if rev == LAST:
        patch = json.loads(git("show", rev + ":work/frappe-adaptation-evidence/e1-55dd8d5/expat-package.json"))
        assert pin == patch["candidate_deb"] and elf["sha256"] == patch["trial"][0].split()[0]
        assert patch["verified_merge"] and "100%: Checks: 5556, Failed: 0" in patch["tests"]
        assert {line.split()[0] for line in patch["linked_sources"]} == {patch["xmlparse_c_before_after"][1]}
    assert report("installed") == json.loads((HERE / "e1-e62d093/installed.json").read_bytes())
    tsv = folder / "trivy.tsv"
    assert sha256(tsv.read_bytes()).hexdigest() == scans["tsv_sha256"]
    rows = sorted(list(csv.reader(tsv.read_text().splitlines(), delimiter="\t"))[1:])
    assert len(earlier) == len(rows) == 78 and len({r[3] for r in rows}) == 39
    for old, row in zip(earlier, rows):
        assert old[:4] == row[:4] and old[5:] == row[5:]
        if row[2] == "libexpat1":
            assert row[4] == elf["package"] != old[4] and row[5] == "-"
        else:
            assert old == row
    assert sum(row[2] == "libexpat1" for row in rows) == 5
    for run in ("pre", "post"):
        for part in ("app", "db", "cache"):
            v = scans[run][part]
            assert (v["critical"], v["high"], v["cves"]) == ((1, 77, 39) if part == "app" else (0, 0, 0))
    tests = report("tests")
    expected = ["TLS ping + login", "max", "records", "files", "create", "invite", "existing", "remove", "deals", "acl"]
    for key in ["browser", "ui", "framework"]:
        assert tests[key]["failed_lines"] == 0
        assert not any(line.startswith("FAIL") for line in tests[key]["observations"])
    assert [s for s in tests["browser"]["observations"] if s.startswith("PASS")] == ["PASS " + s for s in expected]
    assert "PASS usability" in tests["ui"]["observations"]
    recovery, queue, damaged = map(report, ("recovery", "queue", "corrupt"))
    assert recovery["image"] == queue["image"] == damaged["image"] == runtime["image"]
    assert recovery["snapshot"] == queue["snapshot"] == damaged["snapshot"]
    assert recovery["pitr_rows"] == [1, 2] and recovery["matched"]["qa_events"] == 38
    assert recovery["source"] == runtime["project"] != recovery["target"]
    assert recovery["queue_drained_after_target_shutdown"] and recovery["unchanged_source_ids"]
    assert len(damaged["rejected"]) == 4 and all(damaged["rejected"].values())
    assert queue["first"]["calls"] == 1 and queue["restart"]["calls"] == 0
    assert "PASS restoredFiles" in tests["restored-ui"]["observations"]
    for name in ("obs", "obs-repeat"):
        if name == "obs-repeat" and not (folder / "obs-repeat.json").exists():
            continue
        obs = report(name)
        assert obs["ping"]["image"] == runtime["image"] and len(obs["minutes"]) == 5
        assert not obs["report"]["operator_notified"] and not obs["qa"]["operator_notified"]
        assert obs["qa"]["received"]["live_window"] == obs["report"]["assessment"]["alerts"]
    if rev == FIRST:
        assert report("503")["assessment"]["alerts"] == ["HTTP_5XX", "LATENCY"]
        assert report("services")["qa"]["acknowledged"] == 7
        writer, mutations = report("writers"), report("mutations")
        assert writer["image"] == runtime["storage"]["db"] and writer["final_ids"] == [1, 3, 4]
        assert writer["closed_before_eof"] and writer["modified_rows_in_flight"] == 1
        assert sha256((HERE / "e1-res-writer.py").read_bytes()).hexdigest() == mutations["sha256"]
        assert set(mutations["results"]) == {"no_pending_write", "no_kill"}
    print(rev[:7], "evidence consistent, SEC-01 FAIL, G-E1 OPEN")
    return rows


if __name__ == "__main__":
    source = (HERE / "e1-e62d093/trivy.tsv").read_text().splitlines()
    original = sorted(list(csv.reader(source, delimiter="\t"))[1:])
    check(LAST, check(FIRST, original))
