"""Compare the verified application image's Debian inventory with trial-2, offline."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import runpy
import sys
import tarfile


HERE = Path(__file__).resolve().parent
BASE = runpy.run_path(str(HERE / "e1-verify-scans.py"))
read, require, unique = (BASE[name] for name in ("read", "require", "unique"))
HASHES = {
    "script": "6f80b0f6abb8cab473596634d6b749818a7806d0b418c2cfbcf1c8fc8c3ac05e",
    "run.log": "f66c543c4bebefeba6f2c139283f08b787fc6777e396609924f4d190a2f5066a",
    "proof.tar": "b990dae3221549fe32cba7446537fc0eafb6e92ef0ee4c05515f96c807c2b2de",
    "trivy.json": "8cc0149bd12ff0474f751d3071b397dc092390ec7e7ee6d3feb3f9b0b0044e40",
}
REMOVED = {"mariadb-client", "libconfig-inifiles-perl", "liberror-perl", "perl",
           "libperl5.40", "perl-modules-5.40"}
TOOLS = "saures-mariadb-tools"
VERSION = "1:11.8.10+ds-0+deb13u1"
DEB = "12fca321dd2bb26c8dcbb5458f58bb23dd9838faf69e147cd5ea3e0cbe029058"
ORIGINAL_DEB = "087231f324ace049a269ba7681911b3d9fcd7fd026b70fd6ac0fdff1c237ba9b"


def version(p, prefix=""):
    epoch, release = p.get(prefix + "Epoch"), p.get(prefix + "Release")
    return (f"{epoch}:" if epoch else "") + p[prefix + "Version"] + ("-" + release if release else "")


def inventory(report):
    rows, = (row for row in report["Results"] if row["Class"] == "os-pkgs")
    require(rows["Type"] == "debian" and report["Metadata"]["OS"] == {"Family": "debian", "Name": "13.8"})
    packages = {}
    for p in rows["Packages"]:
        name = p["Name"]
        require(name not in packages and p["ID"] == name + "@" + version(p))
        packages[name] = (version(p), p["Arch"], p["SrcName"], version(p, "Src"))
    issues = set()
    for item in rows["Vulnerabilities"]:
        name = item["PkgName"]
        require(item["InstalledVersion"] == packages[name][0] and item["PkgID"] == name + "@" + packages[name][0])
        issues.add((name, item["Severity"], item["VulnerabilityID"], item["InstalledVersion"],
                    item["Status"], item.get("FixedVersion") or "-"))
    require(len(issues) == len(rows["Vulnerabilities"]))
    return packages, issues


def installed(raw):
    result = {}
    for block in raw.decode().strip().split("\n\n"):
        fields = (line.split(":", 1) for line in block.splitlines() if not line[0].isspace())
        p = unique([(key, value.lstrip()) for key, value in fields])
        name = p["Package"]
        require(name not in result and p["Status"] == "install ok installed")
        source, _, sv = p.get("Source", name).partition(" (")
        result[name] = (p["Version"], p["Architecture"], source, sv.removesuffix(")") or p["Version"])
        if name == "perl-base":
            require(p["Essential"] == "yes")
        if name == TOOLS:
            require(p["Source"] == f"mariadb ({VERSION})" and p["Conflicts"] == "mariadb-client")
            require(f"mariadb-client-core (= {VERSION})" in p["Depends"].split(", "))
            require(" " + ORIGINAL_DEB in block.splitlines())
    return result


def counts(packages, issues):
    return dict(packages=len(packages), critical=sum(v[1] == "CRITICAL" for v in issues),
                high=sum(v[1] == "HIGH" for v in issues), cves=len({v[2] for v in issues}))


def compare(gateway, trial):
    totals = BASE["verify"](gateway)
    require(totals["app"] == dict(critical=1, high=72, cves=38))
    require(read(gateway / "rev").decode().strip() == BASE["REVISION"])
    original = read(gateway / "app-scan.json")
    app = json.loads(original, object_pairs_hook=unique)
    require(trial.is_dir() and not trial.is_symlink())
    files = {key: read(trial / key) for key in HASHES}
    require(all(sha256(data).hexdigest() == HASHES[key] for key, data in files.items()))
    lines = files["run.log"].decode().splitlines()
    require("Native client inventory verified" in lines and any(line.startswith(DEB + "  ") for line in lines))
    with tarfile.open(fileobj=BytesIO(files["proof.tar"]), mode="r:") as archive:
        for name in ("var/lib/dpkg/status", "etc/debian_version", "usr/lib/os-release"):
            member = archive.getmember(name)
            require(member.isfile() and archive.extractfile(member).read() == read(trial / "root" / name))
        status = archive.extractfile("var/lib/dpkg/status").read()
    report = json.loads(files["trivy.json"], object_pairs_hook=unique)
    require(report["SchemaVersion"] == 2 and report["ArtifactType"] == "filesystem" and len(report["Results"]) == 1)
    require(report["Trivy"]["Version"] == app["Trivy"]["Version"] == "0.77.0")
    before, previous = inventory(app)
    after, current = inventory(report)
    require(after == installed(status))
    require(before.keys() - after.keys() == REMOVED and after.keys() - before.keys() == {TOOLS})
    require(all(before[p] == after[p] for p in before.keys() & after.keys()))
    require(after[TOOLS] == (VERSION + "+saures1", "amd64", "mariadb", VERSION))
    require(after["mariadb-client-core"] == before["mariadb-client"] == (VERSION, "amd64", "mariadb", VERSION))
    require(counts(before, previous) == dict(packages=261, critical=1, high=71, cves=37))
    require(counts(after, current) == dict(packages=256, critical=1, high=68, cves=37))
    perl = ("HIGH", "CVE-2026-9538", "5.40.1-6+deb13u1", "fix_deferred", "-")
    delta = previous - current
    require(not current - previous and delta == {(p, *perl) for p in ("libperl5.40", "perl", "perl-modules-5.40")})
    require(("perl-base", *perl) in current)
    outside = [(r["Type"], v["PkgName"], v["Severity"], v["VulnerabilityID"]) for r in app["Results"]
               if r["Class"] != "os-pkgs" for v in r.get("Vulnerabilities", [])]
    require(outside == [("python-pkg", "pdfkit", "HIGH", "CVE-2025-26240")])
    return dict(revision="4fc378ef2a2a0fc15d7d00504e38f787ef2a4c22", scope="debian_metadata_trial_only",
                baseline_revision=BASE["REVISION"], baseline_image=app["ArtifactID"], baseline_full=totals["app"],
                baseline_debian=counts(before, previous), trial_debian=counts(after, current),
                untested_in_trial=outside, unchanged_packages=len(before.keys() & after.keys()),
                removed_packages=sorted(REMOVED), added_package=TOOLS, version=after[TOOLS][0],
                source=after[TOOLS][2], source_version=after[TOOLS][3], removed_rows=sorted(delta),
                row_fields=["package", "severity", "id", "installed", "status", "fixed"],
                added_rows=[], retained_row=("perl-base", *perl), trivy=report["Trivy"]["Version"],
                sha256={**HASHES, "status": sha256(status).hexdigest(), "tools.deb": DEB,
                        "mariadb-client.deb": ORIGINAL_DEB, "app-scan.json": sha256(original).hexdigest()})


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Usage: python -B e1-client-compare.py GATEWAY TRIAL")
    try:
        result = compare(Path(sys.argv[1]), Path(sys.argv[2]))
    except Exception:
        raise SystemExit("Client trial evidence mismatch") from None
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
