"""Reconcile the previous and current offline image reports. Never filters the scanner."""
import csv
import json
from collections import Counter
from pathlib import Path
import sys


def read(path):
    with path.open() as file:
        return list(csv.DictReader(file, delimiter="\t"))


def key(row):
    return (row["Severity"], row["Type"], row["Package"], row["ID"])


def assess(previous, current, tracker):
    original = read(previous / "trivy.tsv")
    found = read(current / "trivy.tsv")
    if len(set(map(key, original))) != len(original) or len(set(map(key, found))) != len(found):
        raise ValueError("Check duplicate locations manually")
    if not found or set(r["Status"] for r in found) != {"REVIEW_PENDING"}:
        raise ValueError("Require the full unfiltered HIGH and CRITICAL report")
    data = json.loads(tracker.read_bytes())
    ids = {r["ID"] for r in original + found if r["Type"] == "debian"}
    by_cve = {}
    for source, issues in data.items():
        for cve in ids.intersection(issues):
            if "trixie" in issues[cve]["releases"]:
                if cve in by_cve:
                    raise ValueError("Ambiguous source package " + cve)
                by_cve[cve] = source, issues[cve]["releases"]["trixie"]
    if set(by_cve) != ids:
        raise ValueError("Incomplete Debian source mapping")
    old = {key(r): r for r in original}
    new = {key(r): r for r in found}
    results = []
    for k in sorted(old.keys() | new.keys()):
        _, kind, package, cve = k
        source, release = by_cve.get(cve, ("-", {}))
        installed = new.get(k, {}).get("Installed", "-")
        fixed = release.get("fixed_version", "-")
        if k not in new:
            verdict = "ABSENT_IN_RESCAN"
        elif k not in old:
            verdict = "NEW_REVIEW_REQUIRED"
        elif source == "libxml2" and installed.endswith("+saures1"):
            verdict = "CHECK_BACKPORT"
        elif release.get("status") == "resolved" and installed == fixed:
            verdict = "CHECK_VENDOR_DISCREPANCY"
        elif kind == "python-pkg" and package == "setuptools":
            verdict = "CHECK_VENDORED_SUBSET"
        else:
            verdict = "OPEN"
        results.append([*k, old.get(k, {}).get("Installed","-"), installed, source,
                        release.get("status", "-"), fixed, verdict])
    with (current/"review.tsv").open("w") as file:
        out = csv.writer(file, delimiter="\t", lineterminator="\n")
        out.writerow(["Severity","Type","Package","ID","Before","After","DebianSource","Trixie","Fixed","Review"])
        out.writerows(results)
    print(Counter(row[-1] for row in results))


if __name__ == "__main__":
    assess(*map(Path, sys.argv[1:]))
