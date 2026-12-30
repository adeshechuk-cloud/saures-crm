"""Cross-check a local B01 rehearsal against the exact self-hosted GitHub job.

This receipt checks the runner assignment as well as the four outputs. The
independent gate still uses e1_review.inventory to check recency and provenance.
"""
import re

REPO = "adeshechuk-cloud/saures-crm"
BRANCH = "dev/frappe-crm"
WORKFLOW = ".github/workflows/frappe-checks.yml"
FILES = ("frappe-candidate.json", "frappe-environment.json", "frappe-offline.zip", "frappe-e1-plan.json")
STEPS = ("Run actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683",
         "Check trace, Compose, regressions and gate refusals")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verify(run, job, log, *, revision, tree, hashes, run_id, job_id, runner_id):
    require(all(isinstance(x, str) and re.fullmatch("[0-9a-f]{40}", x) for x in (revision, tree))
            and isinstance(hashes, dict) and set(hashes) == set(FILES)
            and all(isinstance(h, str) and re.fullmatch("[0-9a-f]{64}", h) for h in hashes.values()),
            "Expected one pre-checked commit, tree and four outputs")
    require(isinstance(run, dict) and isinstance(job, dict) and isinstance(log, str), "Invalid response")
    attempt = run.get("run_attempt")
    require(all(type(i) is int and i > 0 for i in
                (run_id, job_id, runner_id, attempt, run.get("id"), job.get("id"), job.get("run_id"),
                 job.get("runner_id"), job.get("run_attempt"))), "Missing positive identifier")
    for repo in (run.get("repository"), run.get("head_repository")):
        require(isinstance(repo, dict) and repo.get("full_name") == REPO and repo.get("private") is True,
                "Unexpected repository")
    require(run["id"] == job["run_id"] == run_id and job["id"] == job_id and job["runner_id"] == runner_id
            and job["run_attempt"] == attempt and run.get("path") == WORKFLOW and run.get("event") == "push"
            and run.get("head_branch") == BRANCH and job.get("name") == "offline"
            and job.get("labels") == ["saures-e0-" + revision], "Wrong job or runner")
    for entry in (run, job):
        require(entry.get("head_sha") == revision and entry.get("status") == "completed"
                and entry.get("conclusion") == "success", "Unsuccessful or unrelated check")
    steps = job.get("steps")
    require(isinstance(steps, list) and all(isinstance(s, dict) for s in steps), "Invalid step list")
    observed = [(s.get("name"), s.get("status"), s.get("conclusion")) for s in steps if s.get("name") in STEPS]
    require(observed == [(s, "completed", "success") for s in STEPS], "Missing or ambiguous CI steps")
    expected = ["E1 inventory SHA256 " + hashes[FILES[-1]], f"E0 revision {revision} tree {tree}",
                *(f"E0 SHA256 {hashes[name]} {name}" for name in FILES[:-1])]
    lines = []
    for line in log.splitlines():
        stamp, _, message = line.partition(" ")
        if message.startswith(("E0 revision ", "E0 SHA256 ", "E1 inventory ")):
            require(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z", stamp), "Missing job timestamp")
            lines.append(message)
    require(lines == expected, "Unexpected CI output")
    return dict(revision=revision, tree=tree, hashes=dict(hashes), run_id=run_id,
                attempt=attempt, job_id=job_id, runner_id=runner_id, verified=True)
