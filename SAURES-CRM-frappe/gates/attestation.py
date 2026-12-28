"""Verify a single owner-pinned, independently signed E0 design review. No site access."""
import hashlib
import io
import json
import os
import re
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from check import BRANCH, E0, E1, REPO, ROOT, SOURCES, WORKFLOW, checkout
from environment import collect as collect_environment

PURPOSE = "frappe-e0-synthetic-design-v1"
NAMESPACE = "saures-e0-review"
FILES = ("frappe-candidate.json", "frappe-environment.json")
STEP = "Check trace, Compose, regressions and gate refusals"
CHECKOUT = "Run actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683"


class Rejected(ValueError):
    """Only static, non-sensitive diagnostics may be exposed to the CLI."""


def require(condition, reason):
    if not condition:
        raise Rejected(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def package(candidate, environment):
    files = {name: (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()
             for name, value in zip(FILES, (candidate, environment))}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for name, content in files.items():
            archive.writestr(zipfile.ZipInfo(name), content)
    files["frappe-offline.zip"] = buf.getvalue()
    return files


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def github(path, *, log=False):
    # Read the token only for the fixed GitHub origin. Never pass it to a log URL.
    client = urllib.request.build_opener(NoRedirect)
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/{path}",
                                 headers={"Authorization": "Bearer " + _token(),
                                          "User-Agent": "saures-e0-check"})
    try:
        response = client.open(req, timeout=30)
    except urllib.error.HTTPError as error:
        if not log or error.code != 302:
            raise
        url = error.headers["Location"]
        target = urllib.parse.urlsplit(url)
        require(target.scheme == "https" and target.netloc.endswith(".blob.core.windows.net")
                and not target.username, "Unexpected log origin")
        response = client.open(url, timeout=40)
    with response:
        data = response.read(4_000_001)
    require(len(data) <= 4_000_000, "Oversize GitHub response")
    return data.decode("utf-8-sig") if log else json.loads(data)


def _token():
    # The credential helper belongs to the trusted verifier, never to the candidate.
    result = subprocess.run(["git", "credential", "fill"], cwd="/", capture_output=True,
                            input=f"protocol=https\nhost=github.com\npath={REPO}.git\n\n",
                            text=True, check=True, timeout=20, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    password, = [s[9:] for s in result.stdout.splitlines() if s.startswith("password=")]
    require(bool(password), "No GitHub credential")
    return password


def git(*args):
    return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=ROOT, timeout=30)


def remote_tag(name, kind):
    ref = "tags/audit/" + name
    obj = github("git/ref/" + ref)
    oid = obj["object"]["sha"]
    require(obj["ref"] == "refs/" + ref and obj["object"]["type"] == kind
            and re.fullmatch("[0-9a-f]{40}", oid)
            and git("rev-parse", "--verify", "refs/" + ref).decode().strip() == oid,
            "Remote tag mismatch")
    return oid


def authority(revision, run, pin):
    parent = git("rev-parse", revision + "^").decode().strip()
    tag = remote_tag("e0-key-" + parent[:7], "tag")
    body = git("cat-file", "tag", tag)
    require(body.startswith(f"object {parent}\ntype commit\n".encode()), "Wrong key registration")
    key, = [s for s in body.splitlines() if s.startswith(b"ssh-ed25519 ")]
    fingerprint = subprocess.check_output(["ssh-keygen", "-lf", "-", "-E", "sha256"],
                                          input=key + b"\n", timeout=10).decode().split()[1]
    trust = {"profile": PURPOSE, "repository": REPO, "revision": revision, "run_id": run,
             "key_tag": tag, "fingerprint": fingerprint, "archive": "private-git-reproduction"}
    require(sha(encode(trust)) == pin, "Owner trust binding mismatch")
    return key, trust


def signature(key, data, sig):
    require(re.fullmatch(rb"-----BEGIN SSH SIGNATURE-----\n[A-Za-z0-9+/=\n]+-----END SSH SIGNATURE-----\n", sig),
            "Malformed SSH signature")
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory)
        (path / "allowed").write_bytes(b"auditor " + key + b"\n")
        (path / "statement.sig").write_bytes(sig)
        result = subprocess.run(["ssh-keygen", "-Y", "verify", "-I", "auditor", "-n", NAMESPACE,
                                 "-f", "allowed", "-s", "statement.sig"], input=data, cwd=path,
                                capture_output=True, timeout=15)
        require(result.returncode == 0, "Invalid independent signature")


def check_ci(candidate, run_id, hashes, *, plan_hash=None):
    run = github(f"actions/runs/{run_id}")
    revision = candidate["revision"]
    attempt = run["run_attempt"]
    require(run["repository"]["full_name"] == run["head_repository"]["full_name"] == REPO
            and run["repository"]["private"] is True and run["id"] == run_id
            and run["head_branch"] == BRANCH and run["event"] == "push" and run["path"] == WORKFLOW
            and run["head_sha"] == revision and run["status"] == "completed"
            and run["conclusion"] == "success" and type(attempt) is int and attempt > 0, "Untrusted run")
    created = datetime.fromisoformat(run["created_at"])
    finished = datetime.fromisoformat(run["updated_at"])
    now = datetime.now(timezone.utc)
    require(now - timedelta(days=14) <= created <= finished <= now, "Expired or future CI")
    page = github(f"actions/runs/{run_id}/attempts/{attempt}/jobs")
    job, = page["jobs"]
    require(page["total_count"] == 1 and job["run_id"] == run_id and job["run_attempt"] == attempt
            and job["head_sha"] == revision and job["name"] == "offline"
            and job["labels"] == ["saures-e0-" + revision] and job["status"] == "completed"
            and job["conclusion"] == "success" and type(job["id"]) is int, "Untrusted job")
    for step in (CHECKOUT, STEP):
        require([s["conclusion"] for s in job["steps"] if s["name"] == step] == ["success"],
                "Required step missing or skipped")
    log = github(f"actions/jobs/{job['id']}/logs", log=True)
    lines = [s.partition(" ")[2] for s in log.splitlines()]
    expected = [f"E0 revision {revision} tree {candidate['tree']}"]
    expected.extend(f"E0 SHA256 {v} {k}" for k, v in hashes.items())
    require([s for s in lines if s.startswith(("E0 revision ", "E0 SHA256 "))] == expected,
            "CI output mismatch")
    if plan_hash:
        require([s for s in lines if s.startswith("E1 inventory ")] ==
                ["E1 inventory SHA256 " + plan_hash], "E1 plan mismatch")
    return {"attempt": attempt, "job_id": job["id"], "created_at": run["created_at"]}


def statement(candidate, trust, ci, hashes, report):
    return {"trust": trust, "ci": ci, "tree": candidate["tree"], "hashes": hashes,
            "gate": E0, "verdict": "REVIEW_PASS", "report_sha256": sha(report),
            "criteria": {k: "VERIFIED_TEST" for k in SOURCES},
            "open_high_or_critical": [], "mandatory_blockers": [],
            "dependent_operations_blocked": True, "import_allowed": False, "promotion_allowed": False}


def verify(candidate, run_id, pin):
    require(run_id > 0 and re.fullmatch("[0-9a-f]{64}", pin), "Missing external trust pin")
    revision = candidate["revision"]
    key, trust = authority(revision, run_id, pin)
    proof = remote_tag("e0-proof-" + revision, "commit")
    header = git("cat-file", "commit", proof).split(b"\n\n", 1)[0]
    require(b"\nparent " not in header and proof != revision, "Expected a detached root")

    def read(name):
        obj = proof + ":" + name
        require(int(git("cat-file", "-s", obj)) <= 1_000_000, "Oversize evidence")
        return git("cat-file", "blob", obj)

    data = read("attestation.json")
    signature(key, data, read("attestation.json.sig"))
    report = read("review.md")
    require(report.startswith(b"# REVIEW_PASS\n") and revision.encode() in report,
            "Missing positive review for this revision")
    sections = report.decode().split("\n## ")[1:]
    require(len(sections) == len(SOURCES)
            and {s.partition("\n")[0] for s in sections if s.partition("\n")[2].strip()} == set(SOURCES),
            "Incomplete review criteria")
    files = package(candidate, collect_environment(revision))
    require(read("frappe-offline.zip") == files["frappe-offline.zip"], "Archive mismatch")
    hashes = {k: sha(v) for k, v in files.items()}
    ci = check_ci(candidate, run_id, hashes)
    expected = statement(candidate, trust, ci, hashes, report)
    require(data == encode(expected), "Signed scope or evidence mismatch")
    require(checkout(revision) == candidate["tree"], "Changed checkout")
    return {"revision": revision, "tree": candidate["tree"], "proof": proof, "trust_sha256": pin,
            "statement_sha256": sha(data), "manifest_sha256": hashes[FILES[0]], "ci": ci,
            "run_id": run_id, "review": "REVIEW_PASS", "profile": PURPOSE,
            E0: "GATE_PASS_TECH", E1: "OPEN", "dependent_operations_blocked": True,
            "promotion_allowed": False, "import_allowed": False, "deployment_allowed": False}
