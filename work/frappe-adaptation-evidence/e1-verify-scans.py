"""Offline verification of the three private Trivy reports for ebb25f7."""
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

PUBLIC = Path(__file__).resolve().parent / "e1-444630f"
REVISION = "ebb25f77734bc4f5dabe1329bcf77c0c2942235e"
SERVICES = ("app", "db", "cache")


def require(ok):
    if not ok:
        raise ValueError("Inconsistent evidence")


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def read(path):
    require(path.is_file() and not path.is_symlink())
    return path.read_bytes()


def verify(folder):
    require(folder.is_dir() and not folder.is_symlink())
    ref = json.loads(read(PUBLIC / "gateway-scans.json"), object_pairs_hook=unique)
    require(ref["revision"] == REVISION and set(ref["images"]) == set(ref["image"]) == set(SERVICES))
    data = read(PUBLIC / "trivy.tsv")
    require(sha256(data).hexdigest() == ref["tsv_sha256"])
    header, *lines = data.decode("utf-8").splitlines()
    require(header == "Type\tSeverity\tPackage\tID\tInstalled\tFixed")
    table = sorted(tuple(line.split("\t")) for line in lines)
    require(table and all(len(row) == 6 for row in table))

    totals = {}
    for service in SERVICES:
        expected = ref["image"][service]
        blob = read(folder / f"{service}-scan.json")
        require(sha256(blob).hexdigest() == expected["sha256"])
        report = json.loads(blob, object_pairs_hook=unique)
        image = ref["images"][service]
        require(re.fullmatch("sha256:[0-9a-f]{64}", image)
                and report["ArtifactID"] == report["Metadata"]["ImageID"] == image)
        require(report["SchemaVersion"] == 2 and report["ArtifactType"] == "container_image"
                and isinstance(report["Results"], list) and report["Results"])
        rows = sorted((result["Type"], item["Severity"], item["PkgName"], item["VulnerabilityID"],
                       item["InstalledVersion"], item.get("FixedVersion") or "-")
                      for result in report["Results"] for item in result.get("Vulnerabilities", []))
        # The published TSV is the application inventory. The two storage scans must be empty.
        require(rows == (table if service == "app" else []))
        counts = dict(critical=sum(row[1] == "CRITICAL" for row in rows),
                      high=sum(row[1] == "HIGH" for row in rows), cves=len({row[3] for row in rows}))
        require(counts["critical"] + counts["high"] == len(rows))
        require(all(type(expected[k]) is int and expected[k] == v for k, v in counts.items()))
        totals[service] = counts
    return totals


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -B e1-verify-scans.py DIRECTORY")
    try:
        totals = verify(Path(sys.argv[1]))
    except Exception:
        raise SystemExit("Trivy report verification failed") from None
    print(json.dumps(dict(revision=REVISION, verified=totals)))
