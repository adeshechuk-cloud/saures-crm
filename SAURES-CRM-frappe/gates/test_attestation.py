"""Synthetic reviews and stubbed GitHub responses. No network or live keys."""
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import attestation as a
import check


class ReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.key = Path(tmp.name) / "test"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(cls.key)], check=True)
        cls.public = cls.key.with_suffix(".pub").read_bytes().strip()
        cls.fp = subprocess.check_output(["ssh-keygen", "-lf", str(cls.key) + ".pub", "-E", "sha256"]
                                         ).decode().split()[1]

    def sign(self, value):
        self.blobs["attestation.json"] = value
        self.blobs["attestation.json.sig"] = subprocess.run(
            ["ssh-keygen", "-Y", "sign", "-f", str(self.key), "-n", a.NAMESPACE],
            input=value, capture_output=True, check=True).stdout

    def setUp(self):
        self.rev, self.parent, self.proof = "a"*40, "b"*40, "c"*40
        self.candidate = {"revision": self.rev, "tree": "d"*40}
        self.trust = {"profile": a.PURPOSE, "repository": a.REPO, "revision": self.rev,
                      "run_id": 42, "key_tag": "e"*40, "fingerprint": self.fp,
                      "archive": "private-git-reproduction"}
        self.pin = a.sha(a.encode(self.trust))
        self.files = a.package(self.candidate, {})
        hashes = {k: a.sha(v) for k, v in self.files.items()}
        t = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
        repo = {"full_name": a.REPO, "private": True}
        self.run = {"repository": repo, "head_repository": repo, "id": 42, "head_branch": a.BRANCH,
                    "event": "push", "path": a.WORKFLOW, "head_sha": self.rev, "status": "completed",
                    "conclusion": "success", "run_attempt": 2, "created_at": t, "updated_at": t}
        self.job = {"id": 71, "run_id": 42, "run_attempt": 2, "head_sha": self.rev, "name": "offline",
                    "labels": ["saures-e0-" + self.rev], "status": "completed", "conclusion": "success",
                    "steps": [{"name": n, "conclusion": "success"} for n in (a.CHECKOUT, a.STEP)]}
        self.log = f"T E0 revision {self.rev} tree {'d'*40}\n" + "".join(
            f"T E0 SHA256 {v} {k}\n" for k, v in hashes.items())
        report = b"# REVIEW_PASS\n" + self.rev.encode()
        report += "".join(f"\n## {name}\nSynthetic observation" for name in a.SOURCES).encode()
        self.blobs = {"review.md": report, "frappe-offline.zip": self.files["frappe-offline.zip"]}
        self.data = a.statement(self.candidate, self.trust, {"attempt": 2, "job_id": 71, "created_at": t},
                                hashes, report)
        self.sign(a.encode(self.data))
        for name, fn in (("github", self.api), ("git", self.git), ("collect_environment", lambda rev: {}),
                         ("checkout", lambda rev: self.candidate["tree"])):
            stub = patch.object(a, name, fn)
            stub.start()
            self.addCleanup(stub.stop)

    def api(self, path, **kw):
        if path.startswith("git/ref/"):
            name = path.removeprefix("git/ref/")
            kind, oid = self.refs[name]
            return {"ref": "refs/" + name, "object": {"type": kind, "sha": oid}}
        return {"actions/runs/42": self.run,
                "actions/runs/42/attempts/2/jobs": {"jobs": [self.job], "total_count": 1},
                "actions/jobs/71/logs": self.log}[path]

    @property
    def refs(self):
        return {"tags/audit/e0-key-" + self.parent[:7]: ("tag", "e"*40),
                "tags/audit/e0-proof-" + self.rev: ("commit", self.proof)}

    def git(self, cmd, *args):
        if cmd == "rev-parse":
            if args == (self.rev + "^",):
                return self.parent.encode()
            return self.refs[args[-1].removeprefix("refs/")][1].encode()
        if args[0] == "commit":
            return self.proof.encode()
        if args[0] == "tag":
            return f"object {self.parent}\ntype commit\n\n".encode() + self.public
        value = self.blobs[args[1].split(":")[1]]
        return str(len(value)).encode() if args[0] == "-s" else value

    def verify(self):
        return a.verify(self.candidate, 42, self.pin)

    def test_design_only(self):
        result = self.verify()
        self.assertEqual(result[a.E0], "GATE_PASS_TECH")
        self.assertEqual(result[a.E1], "OPEN")
        for field in ("promotion_allowed", "import_allowed", "deployment_allowed"):
            self.assertIs(result[field], False)

    def test_external_pin(self):
        for change in ({"run_id": 43}, {"revision": "f"*40}, {"key_tag": "f"*40}, {"fingerprint": "other"}):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "trust binding"):
                a.verify(self.candidate, 42, a.sha(a.encode({**self.trust, **change})))
        with patch.object(a, "github", side_effect=AssertionError), self.assertRaises(ValueError):
            a.verify(self.candidate, 42, "")

    def test_tampering(self):
        for name, value in list(self.blobs.items()):
            with self.subTest(name=name), patch.dict(self.blobs, {name: value + b"X"}), self.assertRaises(ValueError):
                self.verify()

    def test_incomplete_report(self):
        self.blobs["review.md"] = b"# REVIEW_PASS\n" + self.rev.encode()
        self.sign(a.encode({**self.data, "report_sha256": a.sha(self.blobs["review.md"])}))
        with self.assertRaisesRegex(ValueError, "Incomplete review criteria"):
            self.verify()

    def test_signed_wrong_scope(self):
        for change in ({"criteria": {}}, {"gate": a.E1}, {"verdict": "REVIEW_PENDING"},
                       {"import_allowed": 0}, {"mandatory_blockers": ["E0-ACL"]},
                       {"open_high_or_critical": ["H"]}, {"dependent_operations_blocked": False}):
            self.sign(a.encode({**self.data, **change}))
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "scope"):
                self.verify()

    def test_run_and_job(self):
        old = (datetime.now(timezone.utc) - timedelta(days=15)).isoformat()
        future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        for target, changes in [(self.run, {"event": "pull_request", "head_sha": self.parent, "path": "fake",
                                          "head_branch": "other", "created_at": old, "updated_at": future,
                                          "conclusion": "skipped"}),
                                (self.job, {"run_attempt": 1, "labels": [], "steps": [], "head_sha": self.parent,
                                            "conclusion": "failure", "run_id": 9})]:
            for k, v in changes.items():
                with self.subTest(k=k), patch.dict(target, {k: v}), self.assertRaises(ValueError):
                    self.verify()

    def test_log_mismatch(self):
        for bad in ("", self.log * 2, self.log.replace("SHA256", "other")):
            with patch.object(self, "log", bad), self.assertRaisesRegex(ValueError, "CI output"):
                self.verify()

    def test_e1_never_consumes_external_review(self):
        with patch("sys.argv", ["check.py", "--revision", self.rev, "--require-gate", a.E1,
                                "--attest-run", "42"]), patch("sys.stderr"), self.assertRaises(SystemExit) as err:
            check.main()
        self.assertEqual(err.exception.code, 2)
