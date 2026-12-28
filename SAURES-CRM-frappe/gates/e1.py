"""E1 evidence plan. Replay the specific predecessor in an isolated, clean clone on request."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from check import BRANCH, E0, E1, REPO, ROOT, checkout, collect, git, require

PRIOR = "cbfad811067dc4364cf16269276fb6e874148e7e"
PROOF = "14c529b5ff04660ef4af55add28b2bc84d4cf73e"
RUN = 52361828640
BLOCKERS = {"E1-PRIOR", "E1-CI", "E1-B01", "E1-TEST", "E1-REVIEW"}
SPECIAL = {"B01", "OWN-11", "NFR-07", "NFR-09", "NFR-10", "NFR-11", "NFR-12",
           "RES-02", "SEC-01", "OBS-01"}
EARLY = {"SUP-01", "SUP-02", "SUP-03", "SUP-04", "FR-11-10"}


def verify_result(result):
    # Only consume stdout from the live, pinned verifier below, never a saved decision file.
    require(result["revision"] == PRIOR and result["proof"] == PROOF and result["run_id"] == RUN
            and result["profile"] == "frappe-e0-synthetic-design-v1" and result["review"] == "REVIEW_PASS"
            and result[E0] == "GATE_PASS_TECH" and result[E1] == "OPEN"
            and result["dependent_operations_blocked"] is True
            and all(result[key] is False for key in ("promotion_allowed", "import_allowed", "deployment_allowed")),
            "Wrong predecessor scope")


def replay_env():
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("GIT_", "PYTHON"))}
    return {**env, "GIT_NO_REPLACE_OBJECTS": "1", "GIT_TERMINAL_PROMPT": "0"}


def replay(revision):
    require(os.environ.get("SAURES_E0_TRUST_SHA256"), "External predecessor pin required")
    env = replay_env()
    subprocess.run(["git", "merge-base", "--is-ancestor", PRIOR, revision], cwd=ROOT, env=env,
                   check=True, timeout=30)
    # No templates, checkout hooks, inherited local config or installed site files.
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder) / "prior"
        cmd = ["git", "-c", "core.hooksPath=" + os.devnull]
        for args in (["clone", "--quiet", "--template=", "--local", "--no-hardlinks", "--no-checkout",
                      str(ROOT), str(root)],
                     ["-C", str(root), "remote", "set-url", "origin", f"https://github.com/{REPO}.git"],
                     ["-C", str(root), "checkout", "--quiet", "-B", BRANCH, PRIOR]):
            subprocess.run(cmd + args, cwd=ROOT, env=env, check=True, timeout=90)
        raw = subprocess.check_output(
            [sys.executable, "-E", "-s", "-B", "SAURES-CRM-frappe/gates/check.py",
             "--revision", PRIOR, "--require-gate", E0, "--attest-run", str(RUN)],
            cwd=root, env=env, timeout=400)
    result = json.loads(raw)
    verify_result(result)
    return result


def plan(candidate):
    gate = candidate[E1]
    require(set(gate["blockers"]) == BLOCKERS, "Incomplete E1 blockers")
    pairs = gate["w1"]
    tests = [row["test"] for row in pairs]
    require(len(pairs) == len(set(tests)) == len({r["id"] for r in pairs}) == 85
            and all(r["test"] == r["id"].replace("FR-", "AT-") for r in pairs)
            and len(gate["test_ids"]) == len(set(gate["test_ids"])) and set(gate["test_ids"]) == set(tests) | SPECIAL
            and len(gate["early_contracts"]) == len(EARLY) and set(gate["early_contracts"]) == EARLY, "E1 registry mismatch")
    return {
        "revision": candidate["revision"], "tree": candidate["tree"],
        "baseline_sha256": candidate["baseline_sha256"], "foundation": {"revision": PRIOR, "status": "UNVERIFIED"},
        "cases": [{**row, "status": "EVIDENCE_REQUIRED"} for row in pairs],
        "additional": {key: "EVIDENCE_REQUIRED" for key in sorted(SPECIAL)},
        "early_contracts": {key: "EVIDENCE_REQUIRED" for key in sorted(EARLY)},
        "outstanding": sorted(gate["blockers"]), E1: "OPEN", "review": "REVIEW_PENDING",
        "import_allowed": False, "deployment_allowed": False, "promotion_allowed": False,
    }


def clear_config_overrides(environ):
    # A parent process can inject URL-specific helpers or arbitrary -c settings.
    # Ignore those settings in this CLI, but never accept a redirected checkout.
    for key in list(environ):
        if key.upper().startswith("GIT_CONFIG_") or key.upper() == "GIT_CONFIG":
            del environ[key]


def inspect(revision, verify_prior):
    require(not any(k.upper().startswith(("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                                          "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
                                          "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS")) for k in os.environ),
            "Git checkout overrides are not allowed")
    result = plan(collect(revision))
    if verify_prior:
        result["foundation"] = replay(revision)
        result["outstanding"].remove("E1-PRIOR")
        # Surface all changed inputs. Prior attestation never covers this delta.
        result["changes_since_foundation"] = git("diff", "--name-only", PRIOR, revision, "--",
                                                 "SAURES-CRM-frappe", ".github/workflows", "docs/spec",
                                                 "docs/gate-policy.md", "docs/MVP-SCOPE-2026-12-18.md",
                                                 "next/tools").splitlines()
    require(checkout(revision) == result["tree"], "Checkout changed")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--verify-prior", action="store_true")
    args = parser.parse_args()
    clear_config_overrides(os.environ)
    try:
        print(json.dumps(inspect(args.revision, args.verify_prior), indent=2, ensure_ascii=False))
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print("G-E1 GATE_BLOCKED", type(error).__name__, file=sys.stderr)
        sys.exit(2)
