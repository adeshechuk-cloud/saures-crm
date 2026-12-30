"""Synthetic Actions metadata and timestamped ci.sh output, entirely in memory."""
from hashlib import sha256
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e1_b01_ci_evidence import verify

REVISION, TREE = "a"*40, "b"*40
REPO = "adeshechuk-cloud/saures-crm"
BRANCH = "dev/frappe-crm"
CHECKOUT = "Run actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683"
CHECKS = "Check trace, Compose, regressions and gate refusals"
FILES = ("frappe-candidate.json", "frappe-environment.json", "frappe-offline.zip", "frappe-e1-plan.json")
HASHES = {name: sha256(name.encode()).hexdigest() for name in FILES}
PINS = dict(revision=REVISION, tree=TREE, hashes=HASHES, run_id=101, job_id=202, runner_id=303)
LINES = [f"E1 inventory SHA256 {HASHES[FILES[-1]]}", f"E0 revision {REVISION} tree {TREE}",
         *(f"E0 SHA256 {HASHES[name]} {name}" for name in FILES[:-1])]


def log(lines):
    messages = ["Set up job", *lines, "Complete job"]
    return "".join(f"2026-12-30T12:00:{i:02d}.0000000Z {line}\n" for i, line in enumerate(messages))


class Evidence(unittest.TestCase):
    def setUp(self):
        repo = dict(full_name=REPO, private=True)
        common = dict(head_branch=BRANCH, head_sha=REVISION, run_attempt=1, status="completed", conclusion="success")
        self.run = dict(common, id=101, name="Frappe candidate checks", event="push", repository=repo,
                        head_repository=repo.copy(), path=".github/workflows/frappe-checks.yml",
                        created_at="2026-12-30T12:00:00Z", updated_at="2026-12-30T12:00:10Z")
        self.steps = [dict(name=name, number=i, status="completed", conclusion="success")
                      for i, name in enumerate((CHECKOUT, CHECKS), 1)]
        self.job = dict(common, id=202, run_id=101, name="offline", runner_id=303, steps=self.steps,
                        labels=["saures-e0-" + REVISION], started_at=self.run["created_at"],
                        completed_at=self.run["updated_at"])

    def check(self, *, run=None, job=None, lines=LINES, **pins):
        return verify(self.run | (run or {}), self.job | (job or {}), log(lines), **(PINS | pins))

    def test_complete_run_without_checkout_log_line(self):
        result = self.check()
        self.assertIsInstance(result, dict)
        self.assertTrue(result)

    def test_wrong_workflow_or_repository(self):
        for change in (dict(event="workflow_dispatch"), dict(path="other.yml"), dict(head_branch="other"),
                       dict(repository=dict(full_name=REPO, private=False)),
                       dict(repository=dict(full_name="other/repo", private=True)),
                       dict(head_repository=dict(full_name="other/repo", private=True))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.check(run=change)

    def test_run_and_job_identity(self):
        for kind in ("run", "job"):
            for change in (dict(id=404), dict(head_sha="c"*40), dict(run_attempt=2),
                           dict(status="in_progress"), dict(conclusion="failure")):
                with self.subTest(kind=kind, change=change), self.assertRaises(ValueError):
                    self.check(**{kind: change})
        for change in (dict(run_id=404), dict(runner_id=404), dict(name="other"), dict(labels=[]),
                       dict(labels=["saures-e0-"+"c"*40]), dict(labels=self.job["labels"] + ["other"])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.check(job=change)
        with self.assertRaises(ValueError):
            self.check(run=dict(run_attempt=0), job=dict(run_attempt=0))

    def test_required_steps_are_unique_and_successful(self):
        for index, step in enumerate(self.steps):
            rest = self.steps[:index] + self.steps[index+1:]
            skipped = self.steps.copy()
            skipped[index] = dict(step, conclusion="skipped")
            for changed in (rest, self.steps + [step], skipped):
                with self.subTest(step=step["name"], changed=changed), self.assertRaises(ValueError):
                    self.check(job=dict(steps=changed))

    def test_missing_duplicate_or_changed_output(self):
        for index, line in enumerate(LINES):
            for replacement in ([], [line, line], [line + " changed"]):
                with self.subTest(index=index, replacement=replacement), self.assertRaises(ValueError):
                    self.check(lines=LINES[:index] + replacement + LINES[index+1:])
        for expected in (REVISION, TREE, *HASHES.values()):
            with self.subTest(digest=expected), self.assertRaises(ValueError):
                self.check(lines=[s.replace(expected, "f"*len(expected)) for s in LINES])
        with self.assertRaises(ValueError):
            self.check(lines=LINES + ["E0 SHA256 " + "f"*64 + " other.json"])

    def test_external_pins_and_all_four_digests(self):
        for change in (dict(revision="c"*40), dict(tree="c"*40), dict(run_id=404),
                       dict(job_id=404), dict(runner_id=404)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.check(**change)
        for name in FILES:
            for changed in (HASHES | {name: "d"*64}, {k: v for k, v in HASHES.items() if k != name}):
                with self.subTest(name=name, size=len(changed)), self.assertRaises(ValueError):
                    self.check(hashes=changed)


if __name__ == "__main__":
    unittest.main()
