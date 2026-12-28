"""Offline integrity replay of one evidence package, without granting trust or promotion."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
REV = "3efca220527c63e387cc50002995f35acb4ea526"
KEY_TAG = "4c69ecfcf4b4a20b1e41f02d38f90db9a2efe28c"
REPORT_TAG = "3a657b78f933fff14a9a9a78fe63f2899226b1eb"
PROOF = "a561725b1f0acb934ab5293f35787d6383fdf67f"
FINGERPRINT = "SHA256:vdufDLRYe9ecbWYZpj5JPui3liU38J2++y/d9H4tm6c"
REPORT = "98a73a102ad405d62a510312dad29fb392a3b1719b6a661f54ec7ac824bf8b34"
ZIP = "bccc9a56f372150d96ef2a11155c9969198005e0466fc80305b8c302e89da453"
DECISION_TAG = "d30b8eb9437661eb97aecd590643884d1e50e8ba"
RUN_RECORD = "898ffd11873903c40596f36240c88bda4705057abd5081973442425287a017dc"
FILES = ("frappe-candidate.json", "frappe-environment.json")


def require(value, error):
    if not value:
        raise ValueError(error)


def git(*args):
    return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=ROOT, timeout=60)


def resolve(ref):
    return git("rev-parse", "--verify", ref).decode().strip()


def blob(commit, name):
    return git("cat-file", "blob", commit + ":" + name)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def signature(key, report, sig):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory)
        (path / "review.sig").write_bytes(sig)
        (path / "allowed").write_bytes(b"auditor " + key + b"\n")
        result = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", "allowed", "-I", "auditor",
                                 "-n", "saures-e0-review", "-s", "review.sig"],
                                cwd=path, input=report, capture_output=True, timeout=15)
        require(result.returncode == 0, "Invalid SSH signature")


def decision_copy():
    # Compare the transcript with the detached record. Neither authenticates the owner.
    require(resolve("refs/tags/audit/e0-decision-3efca22") == DECISION_TAG, "Changed decision tag")
    message = git("cat-file", "tag", DECISION_TAG).split(b"\n\n", 1)[1]
    require(Path(__file__).with_name("e0-3efca22-owner.json").read_bytes() == message,
            "Decision copy mismatch")
    return json.loads(message)


def verify():
    require(resolve("refs/tags/audit/e0-key-124a096") == KEY_TAG, "Changed key tag")
    require(resolve("refs/tags/audit/e0-3efca22-52346276167") == REPORT_TAG, "Changed evidence tag")
    require(resolve(REPORT_TAG + "^{commit}") == PROOF, "Unknown evidence commit")
    key, = [line for line in git("cat-file", "tag", KEY_TAG).splitlines() if line.startswith(b"ssh-ed25519 ")]
    fp = subprocess.check_output(["ssh-keygen", "-l", "-E", "sha256", "-f", "-"], input=key + b"\n")
    require(fp.decode().split()[1] == FINGERPRINT and blob(PROOF, "reviewer.pub").strip() == key,
            "Unexpected public key")
    report = blob(PROOF, "review.md")
    signature(key, report, blob(PROOF, "review.md.sig"))
    require(digest(report) == REPORT, "Unexpected report")
    archive = blob(PROOF, "frappe-offline.zip")
    require(digest(archive) == ZIP, "Unexpected archive")
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        require(sorted(z.namelist()) == list(FILES), "Unexpected ZIP members")
        files = {name: z.read(name) for name in FILES}
    blockers = blob(PROOF, "blockers.json")
    require(blockers == blob(REV, "SAURES-CRM-frappe/gates/blockers.json"), "Blocker list changed")
    for name, data in {**files, "frappe-offline.zip": archive,
                       "SAURES-CRM-frappe/gates/blockers.json": blockers}.items():
        require(f"| {name} | {digest(data)} |" in report.decode().splitlines(), "Unbound file: " + name)
    candidate, env = (json.loads(files[name]) for name in FILES)
    tree = resolve(REV + "^{tree}")
    require(candidate["revision"] == env["revision"] == REV and candidate["tree"] == env["tree"] == tree
            and REV in report.decode() and tree in report.decode(), "Revision mismatch")
    require(candidate["app_tree"] == resolve(REV + ":SAURES-CRM-frappe/app/saures_crm"), "App mismatch")
    controls = candidate["controls_sha256"]
    require(len(controls) == 29 and env["compose_sha256"] == controls["SAURES-CRM-frappe/infra/compose.yaml"],
            "Control set mismatch")
    for name, expected in controls.items():
        require(digest(blob(REV, name)) == expected, "Control mismatch: " + name)
    for gate in ("G-E0-FOUNDATION", "G-E1"):
        require(candidate[gate]["status"] == "OPEN" and
                candidate[gate]["blockers"] == json.loads(blockers)[gate], "Unexpected gate state")
    require(candidate["promotion_allowed"] is False and candidate["import_allowed"] is False,
            "Unexpected authorization")
    record = blob(PROOF, "github-run.json")
    require(digest(record) == RUN_RECORD, "Changed run record")
    run = json.loads(record)
    decision = decision_copy()
    manifest = digest(files[FILES[0]])
    require(run["head_sha"] == REV and run["tree"] == tree and run["conclusion"] == "success"
            and run["checksums"] == [digest(data) + " " + name for name, data in
                                    {**files, "frappe-offline.zip": archive}.items()], "Run mismatch")
    require(decision["revision"] == REV and decision["evidence_commit"] == PROOF
            and decision["run_id"] == run["id"] and decision["job_id"] == run["job_id"]
            and decision["manifest_sha256"] == manifest and decision["key_fingerprint"] == FINGERPRINT
            and decision["report_sha256"] == REPORT and decision["archive_sha256"] == ZIP
            and decision["scope"] == "G-E0-FOUNDATION" and decision["transferable"] is False
            and decision["promotion_allowed"] is False and decision["import_allowed"] is False
            and decision["review"] == "REVIEW_PENDING", "Decision scope mismatch")
    return {"revision": REV, "manifest_sha256": manifest, "report_sha256": REPORT, "archive_sha256": ZIP,
            "controls_checked": len(controls), "integrity_verified": True,
            "owner_record": "APPROVED_ONCE_TRANSCRIPT", "owner_signature_verified": False,
            "signer_authority": decision["signer_authority"],
            "archive_substitution": decision["archive_substitution"], "review": decision["review"],
            "promotion_allowed": False, "import_allowed": False}


if __name__ == "__main__":
    print(json.dumps(verify(), indent=2))
