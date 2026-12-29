"""Reconcile the cead0f9 image and the separate 392cc37 live observations, offline."""
import csv
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys

if not __debug__:
    raise SystemExit("Assertions required")

HERE = Path(__file__).resolve().parent
OLD = HERE / "e1-392cc37"
NEW = HERE / "e1-cead0f9"
REV = "cead0f940cd6e26f3c27162095de8063eb3f4ce2"
previous = runpy.run_path(str(HERE / "e1-expat-b01-check.py"))


def read(name, folder=NEW):
    return json.loads((folder / (name + ".json")).read_bytes())


def rows(folder):
    data = (folder / "trivy.tsv").read_bytes()
    assert sha256(data).hexdigest() == read("scans", folder)["tsv_sha256"]
    reader = csv.reader(data.decode().splitlines(), delimiter="\t")
    assert next(reader) == ["Type", "Severity", "Package", "ID", "Installed", "Fixed"]
    return sorted(map(tuple, reader))


def check(raw=None):
    for folder in (OLD, NEW):
        previous["verify"](folder)
    build, ci, scans, libs = map(read, ("build", "github", "scans", "bytes"))
    assert build["revision"] == ci["revision"] == REV
    assert build["tree"] == ci["tree"] == previous["git"]("rev-parse", REV + "^{tree}").decode().strip()
    assert build["review"] == "REVIEW_PENDING" and not build["promotion_allowed"]
    assert build["local_build"]["tests"] == {"passed": 109, "skipped": 0}
    assert build["local_build"]["pip_check"] and not build["local_build"]["site_started"]
    old = read("build", OLD)["local_build"]["image"]
    image = build["local_build"]["image"]
    assert old != image == scans["images"]["app"] == libs["image"] == read("elf")["image"]
    assert old == read("old-elf")["image"] == read("stopped")["image"]
    assert old == read("obs-baseline")["ping"]["image"] == read("obs-failure")["report"]["image"]
    hashes = libs["libraries"]
    assert len(hashes) == 13
    for name in ("elf", "old-elf"):
        elf = read(name)
        assert elf["libxml2_sha256"] == elf["extracted_sha256"] == hashes["libxml-candidate"]["sha256"]
        assert elf["consumer"] == "libLLVM.so.19.1"
    trial = read("trial", HERE / "e1-x11")
    assert trial["base_image"] == old and trial["scans"]["after"]["dpkg_sha256"] == scans["dpkg_status"]
    for pkg in trial["packages"].values():
        key = "infra/x11-patches/" + Path(pkg["Filename"]).name
        assert build["pinned_packages"][key] == pkg["SHA256"]
    for entry in trial["trial"][8:14]:
        filename, digest = entry.split()
        assert hashes[filename]["sha256"] == digest
    before, after = rows(OLD), rows(NEW)
    assert len(after) == len(before) == 78 and len({r[3] for r in after}) == 39
    changes = []
    for a, b in zip(before, after):
        assert a[:4] == b[:4] and a[5] == b[5]
        if a != b:
            changes.append([a[2], a[3], a[4], b[4]])
    assert len(changes) == 8 and sorted(changes) == sorted(trial["changed_package_cve_before_after"])
    assert changes == [[v["pkg"], v["id"], v["before"], v["after"]]
                       for v in scans["changes_from_392cc37"]]
    assert [r[3] for r in after if r[1] == "CRITICAL"] == ["CVE-2026-6653"]
    assert sum(r[1] == "HIGH" for r in after) == 77
    assert set(scans["images"]) == {"app", "db", "cache"}
    for service, ident in scans["images"].items():
        expected = after if service == "app" else []
        if service != "app":
            assert ident == read("scans", OLD)["images"][service]
        meta = scans["image"][service]
        assert meta["critical"] == sum(r[1] == "CRITICAL" for r in expected)
        assert meta["high"] == sum(r[1] == "HIGH" for r in expected)
        assert meta["cves"] == len({r[3] for r in expected})
        if raw is not None:
            blob = (raw / (service + "-scan.json")).read_bytes()
            assert sha256(blob).hexdigest() == meta["sha256"]
            data = json.loads(blob)
            assert data["ArtifactID"] == data["Metadata"]["ImageID"] == ident
            assert sorted((r["Type"], v["Severity"], v["PkgName"], v["VulnerabilityID"],
                           v["InstalledVersion"], v.get("FixedVersion") or "-")
                          for r in data["Results"] for v in r.get("Vulnerabilities", [])) == expected


if __name__ == "__main__":
    if len(sys.argv) > 2:
        raise SystemExit("Expected optional directory with original Trivy reports")
    check(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
    print("cead0f9 evidence consistent, SEC-01 FAIL, G-E1 OPEN")
