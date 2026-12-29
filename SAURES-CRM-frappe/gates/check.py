"""Offline Frappe candidate inventory. No site connection or deployment authority."""
import argparse
import csv
import hashlib
import json
import re
import subprocess
import sys
from graphlib import TopologicalSorter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROFILE = ROOT / "SAURES-CRM-frappe"
SPEC = ROOT / "docs/spec"
BRANCH = "dev/frappe-crm"
REPO = "adeshechuk-cloud/saures-crm"
WORKFLOW = ".github/workflows/frappe-checks.yml"
# Reuse only source registry readers. The legacy CI reader targets a different application.
sys.path.insert(0, str(ROOT / "next/tools"))
from candidate_evidence import PINNED_BASELINE_HASH, required_gate_evidence

E0, E1 = "G-E0-FOUNDATION", "G-E1"
CONTROLS = [
    WORKFLOW, "docs/MVP-SCOPE-2026-12-18.md", "docs/gate-policy.md",
    "docs/spec/trace-222.tsv", "docs/spec/dependency-222.json", "next/tools/spec_trace.py", "next/tools/candidate_evidence.py", "next/tools/gate_policy.py",
    "SAURES-CRM-frappe/implementation.md", "SAURES-CRM-frappe/infra/crm-release-tree.json",
    "SAURES-CRM-frappe/infra/decoder.lock", "SAURES-CRM-frappe/infra/renderer.lock", "SAURES-CRM-frappe/infra/media.lock", "SAURES-CRM-frappe/infra/messenger.lock",
    "SAURES-CRM-frappe/infra/test_runtime.py", "SAURES-CRM-frappe/infra/framework_json.py", "SAURES-CRM-frappe/infra/runtime.py",
    "SAURES-CRM-frappe/infra/os-patches.lock", "SAURES-CRM-frappe/infra/js-patches.lock",
    "SAURES-CRM-frappe/infra/runtime-patches.lock", "SAURES-CRM-frappe/infra/xml-patches.lock",
    "SAURES-CRM-frappe/infra/util-patches.lock", "SAURES-CRM-frappe/infra/expat-patches.lock",
    "SAURES-CRM-frappe/infra/debian-libs.lock",
    "SAURES-CRM-frappe/infra/x11-patches.lock", "work/frappe-adaptation-evidence/e1-x11/trial.json",
    "work/frappe-adaptation-evidence/e1-55dd8d5/expat-build.sh",
    "work/frappe-adaptation-evidence/e1-55dd8d5/expat-inputs.sha256",
    "work/frappe-adaptation-evidence/e1-55dd8d5/expat-package.json",
    "work/frappe-adaptation-evidence/e1-55dd8d5/expat-trial.sh",
    "work/frappe-adaptation-evidence/e1-continuation/util-inputs.sha256",
    "work/frappe-adaptation-evidence/e1-continuation/util-build.sh",
    "SAURES-CRM-frappe/infra/libxml2-inputs.sha256", "SAURES-CRM-frappe/infra/libxml2-prepare.sh",
    "SAURES-CRM-frappe/infra/libxml2-rebuild.sh", "SAURES-CRM-frappe/infra/verify_upstream.py",
    "SAURES-CRM-frappe/infra/os-patches.sh", "SAURES-CRM-frappe/infra/js-patches.sh",
    "SAURES-CRM-frappe/infra/Dockerfile", "SAURES-CRM-frappe/infra/frontend.patch",
    "SAURES-CRM-frappe/infra/compose.yaml", "SAURES-CRM-frappe/infra/local.py",
    "SAURES-CRM-frappe/infra/b01.yaml", "SAURES-CRM-frappe/infra/b01.py", "SAURES-CRM-frappe/infra/test_b01.py",
    "work/frappe-adaptation-evidence/e1-service-images/Dockerfile",
    "work/frappe-adaptation-evidence/e1-service-images/packages.lock",
    "work/frappe-adaptation-evidence/e1-service-images/rebuild.py",
    "work/frappe-adaptation-evidence/e1-service-images/check-cache.sh",
    "work/frappe-adaptation-evidence/e1-service-images/check-db.sh",
    "work/frappe-adaptation-evidence/e1-af77e5c/service-images.json",
    "work/frappe-adaptation-evidence/e1-af77e5c/db-derived.json",
    "work/frappe-adaptation-evidence/e1-af77e5c/cache-derived.json",
]


def require(ok, message):
    if not ok:
        raise ValueError(message)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True, timeout=60).strip()


def digest(path):
    require(path.is_file() and path.resolve() == path, "Missing or redirected input")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def checkout(revision):
    require(re.fullmatch("[0-9a-f]{40}", revision) and git("rev-parse", "HEAD") == revision, "Revision mismatch")
    require(git("branch", "--show-current") == BRANCH, "Unexpected branch")
    require(git("remote", "get-url", "origin").removesuffix(".git") in
            (f"https://github.com/{REPO}", f"git@github.com:{REPO}"), "Unexpected origin")
    require(not git("status", "--porcelain", "--untracked-files=all"), "Dirty checkout")
    return git("rev-parse", "HEAD^{tree}")


def baseline():
    manifest = SPEC / "source-222.sha256"
    require(digest(manifest) == PINNED_BASELINE_HASH, "Untrusted source manifest")
    for line in manifest.read_text(encoding="utf-8").splitlines():
        expected, filename = line.split("  ", 1)
        require(digest(SPEC / "2.2.2-tech" / filename) == expected, "Specification changed")


def trace(graph, scope, tests):
    edges = graph["individual_w1_contract_edges"]
    require(len(scope) == 85 and set(edges) == set(scope), "Incomplete W1 scope")
    order = list(TopologicalSorter(edges).static_order())
    require(set(order) == set(scope), "Unexpected W1 prerequisite")
    at = {key: graph["workbook_individual_declarations"][key]["acceptanceTest"] for key in scope}
    require(all(at[key] == key.replace("FR-", "AT-") for key in scope)
            and set(at.values()) == {t for t in tests if t.startswith("AT-")}, "Incomplete AT mapping")
    with (SPEC / "trace-222.tsv").open(encoding="utf-8", newline="") as stream:
        rows = {r["ID"]: r for r in csv.DictReader(stream, delimiter="\t") if r["ID"] in scope}
    require(set(rows) == set(scope), "Missing requirement link")
    return [{"id": key, "requires": edges[key], "test": at[key], "package": rows[key]["Пакет"],
             "related": re.findall(r"(?:DD|OWN)-[0-9]+", rows[key]["DD"] + " " + rows[key]["OWN"])}
            for key in order]


GATES = PROFILE / "gates"
E0_BLOCKERS = {"E0-SCOPE", "E0-ACL", "E0-EXTERNAL", "E0-REVIEW"}
SOURCES = {
    "baseline": "docs/spec/source-222.sha256",
    "W1/FR graph": "docs/spec/dependency-222.json",
    "applicable ADR": "SAURES-CRM-frappe/gates/design.md",
    "environment structure": "SAURES-CRM-frappe/infra/compose.yaml",
    "Threat Model and ACL": "SAURES-CRM-frappe/gates/access.md",
    "applicable E0 decisions": "SAURES-CRM-frappe/gates/foundation.md",
    "blocker register": "SAURES-CRM-frappe/gates/blockers.json",
}


def inventory(graph):
    packages = graph["package_membership"]
    dependencies = graph["hard_prerequisites"]
    order = list(TopologicalSorter(dependencies).static_order())
    require(set(order) == set(dependencies) and len(packages) == 14 and set(packages) <= set(order),
            "Unexpected WBS")
    with (SPEC / "trace-222.tsv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    by_id = {row["ID"]: row for row in rows}
    require(len(rows) == len(by_id) == 410 and set(by_id) == set(graph["workbook_individual_declarations"]),
            "Trace coverage mismatch")
    members = [key for ids in packages.values() for key in ids]
    option_a = {key for key, row in by_id.items() if row["MVP A"] == "Да"}
    support = sorted(key for key in option_a if key.startswith("SUP-"))
    require(len(members) == len(set(members)) == 215 and len(support) == 7
            and option_a == set(members) | set(support)
            and all(by_id[k]["Пакет"] == p for p, keys in packages.items() for k in keys),
            "MVP A membership mismatch")
    return {"packages": packages, "support": support, "prerequisites": dependencies,
            "early": sorted(graph["early_capabilities"])}


# Only the following decisions have owner approval at the stated scope.
# The temporary local role policy does not settle E0-17 for real users.
OWNER_LIMITS = {
    "E0-01": ("1", "Проектная база",
              "Вариант A, Frappe CRM, Frappe ORM, MariaDB, штатный UI, saures_crm, Docker, REST и OpenAPI/Swagger"),
    "E0-17": ("2", "Только текущий локальный контур",
              "System Manager для всех сотрудников до отдельного решения"),
    "E0-25": ("3", "Цели основного контура",
              "50 пользователей, 25 одновременно, доступность 99,5% в месяц, RPO ≤ 15 мин, RTO ≤ 2 ч"),
}


def owner_limits(owner):
    rows = {}
    for line in owner.splitlines():
        if line.startswith("| ") and line.split("|")[1].strip().isdigit():
            item, key, scope, value = (col.strip() for col in line.strip("|").split("|"))
            require(key not in rows, "Duplicate owner decision")
            rows[key] = (item, scope, value)
    require(rows == OWNER_LIMITS, "Owner scope or target mismatch")
    return rows


def decisions(journal, design, access, owner, scopes):
    source = (SPEC / "2.2.2-tech/01_Описание_архитектура_испытания_E0.md").read_text(encoding="utf-8")
    expected = dict(re.findall(r"^\| (E0-\d+) \| ([ВТФ]) \|", source, re.M))
    adrs = re.findall(r"^\| (ADR-\d+) \|", source, re.M)
    require(len(expected) == 33 and len(adrs) == 10 and adrs == re.findall(
        r"^## (ADR-\d+) · .+$", design, re.M), "Incomplete architecture register")
    require(all(title in access for title in ("## ADR-05 ·", "## Поля и производные данные",
            "## Модель угроз и отрицательные испытания")), "Missing access controls")
    limits = owner_limits(owner)
    result = {}
    for line in journal.splitlines():
        if not line.startswith("| E0-"):
            continue
        key, kind, status, scope, note = (col.strip() for col in line.strip("|").split("|"))
        require(key not in result and expected.get(key) == kind, "Unknown, repeated or misclassified decision")
        # Technical readiness and approval of the baseline are separate.
        allowed = {"В": {"OPEN", "PROPOSED"}, "Т": {"PROPOSED"}, "Ф": {"BLOCKED_EXTERNAL"}}
        if key in {"E0-01", "E0-25", "E0-33"}:
            allowed["В"] = {"ACCEPTED_OWNER"}
        elif key == "E0-17":
            allowed["В"] = {"PROPOSED"}
        require(status in allowed[kind],
                "Unsupported decision status")
        require(scope and set(scope.split()) <= scopes and note, "Decision missing scope or evidence request")
        if kind == "В":
            require(key in owner, "Owner agenda incomplete")
        result[key] = {"class": kind, "status": status, "scope": scope.split()}
        if key in limits:
            _, boundary, decision = limits[key]
            result[key]["owner_record"] = {"scope": boundary, "decision": decision, "date": "2026-12-28"}
    require(set(result) == set(expected), "Incomplete decision register")
    return result


def collect(revision):
    tree = checkout(revision)
    baseline()
    # Rebuild the graph from the pinned workbook, checking cycles, membership and mappings.
    subprocess.run([sys.executable, "-B", "next/tools/spec_trace.py", "--check"], cwd=ROOT,
                   check=True, stdout=subprocess.DEVNULL, timeout=120)
    graph = json.loads((SPEC / "dependency-222.json").read_text(encoding="utf-8"))
    foundation, _ = required_gate_evidence(E0)
    scope, tests = required_gate_evidence(E1)
    blockers = json.loads((PROFILE / "gates/blockers.json").read_text(encoding="utf-8"))
    require(set(blockers) == {E0, E1}, "Incomplete blocker register")
    for gate, entries in blockers.items():
        require(isinstance(entries, dict) and entries and all(isinstance(v, str) and v.strip()
                for v in entries.values()), f"Unverified blocker register for {gate}")
    require(set(blockers[E0]) == E0_BLOCKERS and set(foundation) == set(SOURCES), "Incomplete E0 controls")
    wbs = inventory(graph)
    register = decisions(*( (GATES / name).read_text(encoding="utf-8") for name in
                            ("foundation.md", "design.md", "access.md", "owner.md")),
                         set(wbs["packages"]) | set(wbs["support"]))
    files = CONTROLS + git("ls-files", "SAURES-CRM-frappe/gates").splitlines()
    require(set(SOURCES.values()) <= set(files) | {"docs/spec/source-222.sha256"}, "Untracked control")
    result = {
        "profile": "Frappe CRM 16.10.0 / Framework 16.67.1+saures.2 / MariaDB 11.8",
        "repository": REPO, "branch": BRANCH, "revision": revision, "tree": tree,
        "app_tree": git("rev-parse", "HEAD:SAURES-CRM-frappe/app/saures_crm"),
        "baseline_sha256": PINNED_BASELINE_HASH,
        "controls_sha256": {name: digest(ROOT / name) for name in sorted(files)},
        E0: {"status": "OPEN", "conditions": foundation, "blockers": blockers[E0],
             "sources": SOURCES, "decisions": register, "wbs": wbs},
        E1: {"status": "OPEN", "requires": E0, "w1": trace(graph, scope, tests),
             "test_ids": sorted(set(tests) | {"RES-02", "SEC-01", "OBS-01"}),
             "early_contracts": ["SUP-01", "SUP-02", "SUP-03", "SUP-04", "FR-11-10"],
             "blockers": blockers[E1]},
        "review": "REVIEW_PENDING", "ci_attested": False, "import_allowed": False,
        "promotion_allowed": False,
    }
    require(checkout(revision) == tree, "Checkout changed during collection")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--require-gate", choices=(E0, E1))
    parser.add_argument("--attest-run", type=int, help="Verify an external G-E0 review against GitHub")
    parser.add_argument("--e1-bundle", type=Path, help="Externally approved E1 evidence directory")
    args = parser.parse_args()
    if args.e1_bundle is not None and args.require_gate != E1:
        parser.error("--e1-bundle requires --require-gate G-E1")
    if args.attest_run is not None and args.require_gate != E0:
        parser.error("--attest-run is restricted to --require-gate G-E0-FOUNDATION")
    if args.e1_bundle is not None:
        import e1_review
        try:
            outcome = e1_review.verify(args.revision, args.e1_bundle)
        except (ValueError, KeyError, IndexError, TypeError, OSError, RuntimeError, subprocess.SubprocessError) as error:
            print(E1, "GATE_BLOCKED", type(error).__name__, file=sys.stderr)
            return 2
        print(json.dumps(outcome, indent=2))
        return 0
    evidence = collect(args.revision)
    if args.attest_run is not None:
        import os
        import attestation

        try:
            decision = attestation.verify(evidence, args.attest_run, os.environ.get("SAURES_E0_TRUST_SHA256", ""))
        except (ValueError, KeyError, IndexError, TypeError, OSError, subprocess.SubprocessError) as error:
            # Keep tokens, API responses and log redirects out of the decision and diagnostics.
            reason = str(error) if isinstance(error, attestation.Rejected) else type(error).__name__
            print(E0, "GATE_BLOCKED", reason, file=sys.stderr)
            return 2
        print(json.dumps(decision, ensure_ascii=False, indent=2))
        return 0
    print(json.dumps(evidence, ensure_ascii=False, indent=2))
    if args.require_gate:
        # A local inventory cannot attest CI, review, prior gates or owner decisions.
        print(args.require_gate, "OPEN", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
