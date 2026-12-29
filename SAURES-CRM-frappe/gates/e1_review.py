"""Verify an externally pinned E1 bundle. No deployment, import or owner acceptance."""
import json
import os
import re

import attestation as ci
import build
import e1
import environment
from check import E1, checkout, collect, digest, require

REPORTS = {"qa", "audit", "security", "licenses", "b01", "recovery", "monitoring", "tests"}


def inventory(candidate, run_id):
    files = ci.package(candidate, environment.collect(candidate["revision"]))
    hashes = {name: ci.sha(raw) for name, raw in files.items()}
    raw = (json.dumps(e1.plan(candidate), indent=2, ensure_ascii=False) + "\n").encode()
    result = ci.check_ci(candidate, run_id, hashes, plan_hash=ci.sha(raw))
    return dict(result, run_id=run_id, sha256={**hashes, "frappe-e1-plan.json": ci.sha(raw)})


def report_lines(raw):
    """Only unquoted headings in the report body can be evidence targets."""
    fence = None
    text = raw.decode()
    require("<!--" not in text, "HTML comments not allowed in evidence reports")
    for line in text.splitlines():
        if fence:
            if re.fullmatch(fence, line.strip()):
                fence = None
            continue
        opening = re.match(r"^(`{3,}|~{3,})", line.lstrip())
        if opening:
            token = opening[0]
            fence = token[0] + "{" + str(len(token)) + ",}"
            yield "# code"
        elif line.strip():
            yield "# indented code" if line.expandtabs().startswith("    ") else line.strip()


def coverage(candidate, cases, reports):
    gate = candidate[E1]
    expected = set(gate["test_ids"] + gate["early_contracts"])
    expected.update(item for row in gate["w1"] for item in row["related"])
    require(isinstance(cases, dict) and set(cases) == expected, "Incomplete E1 coverage")
    for row in cases.values():
        require(isinstance(row, dict) and row.get("status") == "PASS" and row.get("independent") == "PASS"
                and all(isinstance(row.get(k), str) and row[k].strip()
                        for k in ("implementation", "test", "expected", "actual", "evidence")),
                "Missing postcondition or independent test")
        report, _, section = row["evidence"].partition("#")
        require(report in REPORTS and section and section == section.strip() and section.isprintable(),
                "Malformed evidence section")
        lines = list(report_lines(reports[report + ".md"]))
        heading = "## " + section
        require(lines.count(heading) == 1, "Missing or ambiguous evidence section")
        first = (lines + [""])[lines.index(heading) + 1]
        require(first and not first.startswith(("#", "<!--")), "Empty evidence section")


def unique_keys(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "Ambiguous build record")
    return result


def verify(revision, folder):
    e1.clear_config_overrides(os.environ)
    folder = folder.absolute()
    pin = os.environ.get("SAURES_E1_TRUST_SHA256", "")
    require(re.fullmatch("[a-f0-9]{64}", pin) and pin != os.environ.get("SAURES_E0_TRUST_SHA256")
            and digest(folder / "manifest.json") == pin, "Missing independent approval")
    raw = (folder / "manifest.json").read_bytes()
    manifest = json.loads(raw)
    require(isinstance(manifest, dict) and ci.encode(manifest) == raw and ci.sha(raw) == pin, "Ambiguous manifest")
    require(manifest["revision"] == revision and manifest["gate"] == E1
            and manifest["mandatory_blockers"] == [] and manifest["open_high_or_critical"] == []
            and manifest["verdict"] == "REVIEW_PASS", "Invalid scope")
    run = manifest["ci"]["run_id"]
    require(type(run) is int and run > 0, "Invalid CI run")
    files = manifest["sha256"]
    require(isinstance(files, dict) and set(files) == {"build.json", "cases.json"} | {key + ".md" for key in REPORTS},
            "Incomplete reports")
    data = {}
    for name, expected in files.items():
        path = folder / name
        require(digest(path) == expected, "Changed report")
        data[name] = path.read_bytes()
        require(ci.sha(data[name]) == expected, "Changed report")
    record = json.loads(data["build.json"], object_pairs_hook=unique_keys)
    image = record["local_build"]
    plan = e1.inspect(revision, True)
    tree = plan["tree"]
    require(manifest["tree"] == tree and ci.encode(manifest["foundation"]) == ci.encode(plan["foundation"]),
            "Wrong tree or predecessor")
    candidate = collect(revision)
    require(ci.encode(record) == ci.encode(dict(candidate, local_build=image, inputs_sha256=record["inputs_sha256"]))
            and re.fullmatch("sha256:[a-f0-9]{64}", image["image"]) and image["base"] == build.BASE
            and image["pip_check"] is True and type(image["tests"]["passed"]) is int
            and image["tests"]["passed"] >= 103 and type(image["tests"]["skipped"]) is int
            and image["tests"]["skipped"] == 0
            and image["platform"] == "linux/amd64" and image["network"] == "none"
            and image["source_sha256"] == build.local.source_hash()
            and record["inputs_sha256"] == {k: digest(p) for k, p in build.local.input_files().items()},
            "Unverified build inputs")
    for key in REPORTS:
        report = data[key + ".md"].decode()
        require(report.startswith(f"# PASS {key}\n{revision}\n{image['image']}\n")
                and report.split("\n", 3)[3].strip(), "Missing scoped result")
    cases = json.loads(data["cases.json"])
    require(ci.encode(cases) == data["cases.json"], "Ambiguous cases")
    coverage(candidate, cases, data)
    # Rebuild only after checking all local evidence. Creation metadata may
    # differ, so compare filesystem layers and execution configuration separately.
    repeated = build.build(revision)["local_build"]
    engine = build.local_builder()
    original, rebuilt = (engine.image(item["image"]) for item in (image, repeated))
    require(original["Id"] == image["image"] and rebuilt["Id"] == repeated["image"]
            and original["RootFS"] == rebuilt["RootFS"] and original["Config"] == rebuilt["Config"]
            and ci.encode(image) == ci.encode(dict(repeated, image=image["image"])), "Build mismatch")
    # The build can take over an hour. Its predecessor may have expired or been rerun.
    require(ci.encode(manifest["foundation"]) == ci.encode(e1.replay(revision)),
            "Predecessor changed during review")
    require(ci.encode(manifest["ci"]) == ci.encode(inventory(candidate, run))
            and checkout(revision) == tree, "CI or checkout changed")
    require(digest(folder / "manifest.json") == pin and
            all(digest(folder / name) == expected for name, expected in files.items()), "Evidence changed during review")
    return {E1: "GATE_PASS_TECH", "revision": revision, "tree": tree, "review": "REVIEW_PASS",
            "manifest_sha256": pin, "dependent_operations_blocked": True, "import_allowed": False,
            "promotion_allowed": False, "deployment_allowed": False}
