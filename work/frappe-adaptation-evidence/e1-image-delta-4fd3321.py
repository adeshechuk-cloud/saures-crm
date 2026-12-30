"""Compare full offline Trivy exports for a local client derivative. Never starts a service."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
from urllib.parse import unquote


HERE = Path(__file__).resolve().parent
CLIENT = runpy.run_path(str(HERE / "e1-client-compare.py"))
BASE = CLIENT["BASE"]  # e1-verify-scans.py verifies the original three image reports.
read, unique, require = (BASE[name] for name in ("read", "unique", "require"))
REFERENCE = "d9d91089527df3a54c4d563d103120e25f2122a617e40f47ddfadcaf1b148ff9"
INVENTORY = "dee700f74ff3347658bb09854bbe0a7a03368ad6592e8a9157d96e3ac9b8e009"
REVISION = "4fd3321f3683a998789c1628eb8aa977888787b4"


def decode(raw):
    return json.loads(raw, object_pairs_hook=unique)


def layers(scan, image, version):
    meta = scan["Metadata"]
    require(re.fullmatch("sha256:[a-f0-9]{64}", image) and scan["ArtifactID"] == meta["ImageID"] == image)
    require(scan["SchemaVersion"] == 2 and scan["ArtifactType"] == "container_image")
    require(scan["Trivy"]["Version"] == version)
    config = meta["ImageConfig"]
    require(config["os"] == "linux" and config["architecture"] == "amd64")
    ids = meta["DiffIDs"]
    require(ids and ids == config["rootfs"]["diff_ids"] == [entry["DiffID"] for entry in meta["Layers"]])
    require(all(re.fullmatch("sha256:[0-9a-f]{64}", value) for value in ids))
    return ids


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)


def package_record(package):
    # Trivy regenerates Identifier.UID between images, even for unchanged packages.
    identifier = package["Identifier"].copy()
    require(re.fullmatch("[0-9a-f]{1,16}", identifier.pop("UID")))
    return canonical(package | {"Identifier": identifier})


def check_packages(old, new, added):
    def packages(scan):
        group, = (g for g in scan["Results"] if g["Class"] == "os-pkgs")
        return {p["Name"]: p for p in group["Packages"]}

    # inventory() already checks unique names, versions, architecture and source.
    before, after = packages(old), packages(new)
    for name in before.keys() & after.keys():
        require(package_record(before[name]) == package_record(after[name]))
    tools = after[added]
    # The distro, architecture and epoch are inherited from the Debian client.
    _, sep, qualifiers = before["mariadb-client"]["Identifier"]["PURL"].partition("?")
    require(sep and unquote(tools["Identifier"]["PURL"]) ==
            f'pkg:deb/debian/{added}@{tools["Version"]}-{tools["Release"]}?{unquote(qualifiers)}')
    # Trivy lists regular files from DEBIAN/md5sums. The image test checks symlinks.
    expected = ["/usr/bin/mariadb-" + cmd for cmd in ("admin", "binlog", "dump")]
    require(sorted(tools["InstalledFiles"]) == expected + ["/usr/share/doc/" + added + "/copyright"])
    dependencies = ("debianutils", "mariadb-client-core", "libc6", "libgcc-s1", "libpcre2-posix3",
                    "libssl3t64", "libstdc++6", "zlib1g")
    require(sorted(tools["DependsOn"]) == sorted(after[name]["ID"] for name in dependencies))
    extra = new["Metadata"]["Layers"][len(old["Metadata"]["Layers"]):]
    require(any(tools["Layer"] == {"DiffID": layer["DiffID"], "Digest": layer["Digest"]} for layer in extra))


def languages(scan):
    # Retain repeated Node modules and both Rust targets. Private paths never leave this process.
    packages, issues, targets = Counter(), Counter(), set()
    for group in scan["Results"]:
        if group["Class"] == "os-pkgs":
            continue
        key = (group["Type"], group["Target"])
        require(group["Class"] == "lang-pkgs" and key not in targets and group["Packages"])
        targets.add(key)
        for p in group["Packages"]:
            packages[key + (package_record(p),)] += 1
        for v in group.get("Vulnerabilities", []):
            issues[key + (v["PkgName"], v["Severity"], v["VulnerabilityID"], v["InstalledVersion"],
                          v["Status"], v.get("FixedVersion") or "-", v.get("PkgPath"))] += 1
    return packages, issues


def check_test(path, trial, image, count):
    raw = read(path)
    result = decode(raw)
    require(result["image"] == image and result["base"] == trial["baseline_image"])
    require(type(result["base_layers"]) is int and result["base_layers"] == count)
    require(result["client_reference_sha256"] == REFERENCE and result["package_inventory_sha256"] == INVENTORY)
    require(result["network"] == "none" and result["site_started"] is False and result["pip_check"] is True)
    versions = result["versions"]
    require(versions["crm_commit"] == "3f710ff8f656032a52e9ba7a582d760d78df0d2a")
    require(re.fullmatch(r"3\.14\.[0-9]+", versions["python"]) and type(versions["verified_files"]) is int)
    require((versions["crm"], versions["frappe"], versions["verified_files"]) == ("16.10.0", "16.67.1+saures.2", 1264))
    tests = result["tests"]
    require(type(tests["passed"]) is int and tests["passed"] >= 117)
    require(type(tests["skipped"]) is int and tests["skipped"] == 0)
    return sha256(raw).hexdigest()


def compare(gateway, report, image, image_test=None):
    totals = BASE["verify"](gateway)
    raw = read(HERE / "e1-4fc378e/client.json")
    require(sha256(raw).hexdigest() == REFERENCE)
    trial = decode(raw)
    require(read(gateway / "rev").decode().strip() == BASE["REVISION"] == trial["baseline_revision"])
    first, second = read(gateway / "app-scan.json"), read(report)
    require(sha256(first).hexdigest() == trial["sha256"]["app-scan.json"])
    old, new = decode(first), decode(second)
    parent = layers(old, trial["baseline_image"], trial["trivy"])
    child = layers(new, image, trial["trivy"])
    require(image != trial["baseline_image"] and len(child) > len(parent) and child[:len(parent)] == parent)
    require(canonical(new["Metadata"]["ImageConfig"]["config"]) == canonical(old["Metadata"]["ImageConfig"]["config"]))
    before, previous = CLIENT["inventory"](old)
    after, current = CLIENT["inventory"](new)
    require(CLIENT["counts"](before, previous) == trial["baseline_debian"])
    require(CLIENT["counts"](after, current) == trial["trial_debian"])
    require(before.keys() - after.keys() == set(trial["removed_packages"]))
    require(after.keys() - before.keys() == {trial["added_package"]})
    check_packages(old, new, trial["added_package"])
    require(after[trial["added_package"]] == (trial["version"], "amd64", trial["source"], trial["source_version"]))
    require(not current - previous and sorted(previous - current) == [tuple(row) for row in trial["removed_rows"]])
    require(tuple(trial["retained_row"]) in current)
    software, findings = languages(old)
    require(languages(new) == (software, findings))
    require(sum(findings.values()) == 1 and totals["app"] == trial["baseline_full"])
    other, = findings
    require([other[0], other[2], other[3], other[4]] == trial["untested_in_trial"][0])
    rows = [v for group in new["Results"] for v in group.get("Vulnerabilities", [])]
    full = dict(critical=sum(v["Severity"] == "CRITICAL" for v in rows),
                high=sum(v["Severity"] == "HIGH" for v in rows),
                cves=len({v["VulnerabilityID"] for v in rows}))
    require(full == dict(critical=1, high=69, cves=38))
    hashes = dict(baseline=sha256(first).hexdigest(), candidate=sha256(second).hexdigest(), reference=REFERENCE)
    if image_test is not None:
        hashes["image_test"] = check_test(image_test, trial, image, len(parent))
    return dict(workspace_base=REVISION, baseline_revision=BASE["REVISION"], scope="local_derivative_full_image",
                trivy=trial["trivy"], baseline_image=trial["baseline_image"], candidate_image=image,
                parent_layers=len(parent), candidate_layers=len(child), sha256=hashes,
                baseline_full=totals["app"], candidate_full=full, baseline_debian=trial["baseline_debian"],
                candidate_debian=CLIENT["counts"](after, current), unchanged_language_entries=sum(software.values()),
                unchanged_language_findings=trial["untested_in_trial"], removed_packages=trial["removed_packages"],
                added_package=trial["added_package"], version=trial["version"], row_fields=trial["row_fields"],
                removed_rows=trial["removed_rows"], added_rows=[], retained_row=trial["retained_row"],
                image_test_verified=image_test is not None, installed_b01_verified=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gateway", type=Path)
    parser.add_argument("candidate_scan", type=Path)
    parser.add_argument("candidate_id")
    parser.add_argument("--image-test", type=Path)
    args = parser.parse_args()
    try:
        outcome = compare(args.gateway, args.candidate_scan, args.candidate_id, args.image_test)
    except Exception:
        raise SystemExit("Full image evidence mismatch") from None
    print(json.dumps(outcome, sort_keys=True, separators=(",", ":")))
