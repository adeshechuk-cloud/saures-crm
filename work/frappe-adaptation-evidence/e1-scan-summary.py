"""Produce a minimal comparable inventory from offline Trivy JSON for B01."""
import collections
import csv
import json
from pathlib import Path
import sys


def rows(report):
    for result in report["Results"]:
        for v in result.get("Vulnerabilities", []):
            if v["Severity"] in ("HIGH", "CRITICAL"):
                yield (v["Severity"], v["VulnerabilityID"], result["Type"], v["PkgName"],
                       v["InstalledVersion"], v.get("FixedVersion") or "-",
                       v.get("PkgPath") or result["Target"])


def main(folder, *sources):
    out = Path(folder)
    counts = []
    for source in sources:
        report = json.loads(Path(source).read_bytes())
        items = sorted(rows(report))
        ids = collections.Counter((s, t) for s, _, t, *_ in items)
        for (severity, kind), count in sorted(ids.items()):
            counts.append([report["ArtifactName"], severity, kind, count])
    with (out / "counts.tsv").open("w") as f:
        table = csv.writer(f, delimiter="\t", lineterminator="\n")
        table.writerow(["Image", "Severity", "Type", "Occurrences"])
        table.writerows(counts)
    with (out / "trivy.tsv").open("w") as f:
        table = csv.writer(f, delimiter="\t", lineterminator="\n")
        table.writerow(["Severity", "ID", "Type", "Package", "Installed", "Fixed", "Source", "Status"])
        for item in items:
            table.writerow([*item, "REVIEW_PENDING"])


if __name__ == "__main__":
    main(*sys.argv[1:])
