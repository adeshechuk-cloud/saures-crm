import copy
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
import unittest
from unittest.mock import patch

import attestation as ci
import build
import check
import e1
import e1_review
from monitoring import Minute, drill, evaluate, service_health


class FoundationTests(unittest.TestCase):
    def test_scope(self):
        graph = json.loads((check.SPEC / "dependency-222.json").read_bytes())
        scope, tests = check.required_gate_evidence(check.E1)
        candidate = {"revision": "a"*40, "tree": "b"*40, "baseline_sha256": check.PINNED_BASELINE_HASH,
                     check.E1: {"w1": check.trace(graph, scope, tests),
                                "test_ids": tests + ["RES-02", "SEC-01", "OBS-01"],
                                "early_contracts": sorted(e1.EARLY),
                                "blockers": json.loads((check.GATES / "blockers.json").read_bytes())[check.E1]}}
        result = e1.plan(candidate)
        self.assertEqual(len(result["cases"]), 85)
        self.assertEqual(len(result["additional"]), 10)
        self.assertIn("E1-PRIOR", result["outstanding"])
        self.assertFalse(result["import_allowed"] or result["promotion_allowed"])
        for key in ("w1", "early_contracts", "test_ids"):
            changed = copy.deepcopy(candidate)
            changed[check.E1][key].pop()
            with self.subTest(key=key), self.assertRaises(ValueError):
                e1.plan(changed)

        for key in e1.BLOCKERS:
            changed = copy.deepcopy(candidate)
            del changed[check.E1]["blockers"][key]
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "blockers"):
                e1.plan(changed)

    def test_isolation(self):
        overrides = {"GIT_DIR": "/other", "GIT_CONFIG_COUNT": "1", "GIT_WORK_TREE": "/other",
                     "GIT_CONFIG_KEY_0": "other", "PYTHONPATH": "other", "PYTHONHOME": "other"}
        cleaned = overrides.copy()
        e1.clear_config_overrides(cleaned)
        self.assertEqual(set(cleaned), {"GIT_DIR", "GIT_WORK_TREE", "PYTHONPATH", "PYTHONHOME"})
        with patch.dict("os.environ", overrides), patch.object(e1, "collect") as inventory:
            self.assertFalse(set(e1.replay_env()) & set(overrides))
            with self.assertRaisesRegex(ValueError, "overrides"):
                e1.inspect("a"*40, True)
            inventory.assert_not_called()

    def test_staging_cannot_start_docker_or_report_a_build(self):
        with patch.object(build, "collect", return_value={"tree": "t"}), patch.object(build, "stage"), \
                patch.object(build.local, "source_hash", return_value="digest"), \
                patch.object(build, "checkout", return_value="t"), patch.object(build, "local_builder") as engine:
            result = build.build("a"*40, stage_only=True)
            engine.assert_not_called()
            self.assertNotIn("local_build", result)
            self.assertIs(result["staging"]["image_built"], False)

    @unittest.skipUnless(os.name == "posix", "POSIX umask")
    def test_staging_with_private_umask(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root/"input"
            source.write_bytes(b"test")
            source.chmod(0o600)
            key = "infra/js-patches/test.tgz"
            expected = build.hashlib.sha256(json.dumps({key:build.local.digest(source)}).encode()).hexdigest()
            old = os.umask(0o077)
            try:
                with patch.object(build.local, "input_files", return_value={key:source}), \
                        patch.object(build, "git", return_value=""):
                    build.stage(root/"context", expected)
            finally:
                os.umask(old)
            dest = root/"context/js-patches/test.tgz"
            self.assertEqual(dest.stat().st_mode & 0o777, 0o644)
            self.assertEqual(dest.parent.stat().st_mode & 0o777, 0o755)
            self.assertEqual(source.stat().st_mode & 0o777, 0o600)
            self.assertEqual(root.stat().st_mode & 0o777, 0o700)

    def test_wrong_scope(self):
        verified = {"revision": e1.PRIOR, "proof": e1.PROOF, "run_id": e1.RUN,
                    "profile": "frappe-e0-synthetic-design-v1", "review": "REVIEW_PASS",
                    check.E0: "GATE_PASS_TECH", check.E1: "OPEN", "dependent_operations_blocked": True,
                    "deployment_allowed": False, "import_allowed": False, "promotion_allowed": False}
        e1.verify_result(verified)
        for key in verified:
            with self.subTest(key=key), self.assertRaises(ValueError):
                e1.verify_result({**verified, key: 0})

    def test_no_pin_no_execution(self):
        with patch.dict("os.environ", {"SAURES_E0_TRUST_SHA256": ""}), patch("subprocess.run") as run:
            with self.assertRaises(ValueError):
                e1.replay("0"*40)
            run.assert_not_called()


class MonitoringTests(unittest.TestCase):
    def test_immediate_probes(self):
        with self.assertRaises(ValueError):
            service_health(live=True, db="unknown", queue=True, optional=True)
        result = service_health(live=True, db=False, queue=False, optional=False)
        self.assertEqual(result["alerts"], ["DATABASE", "QUEUE", "BACKGROUND"])
        self.assertEqual(result["readiness"], "NOT_READY")

    def test_obs_failures(self):
        results = drill()
        for name, alarm in (("db_down", "DATABASE"), ("queue_down", "QUEUE"),
                            ("oldest_pending", "OUTBOX_LAG"), ("backup_missed", "BACKUP_MISSING"),
                            ("binlog_missed", "BINLOG_MISSING"), ("tls_short", "TLS_EXPIRING"),
                            ("server_errors", "HTTP_5XX"), ("slow", "LATENCY")):
            self.assertEqual(results[name]["alerts"], [alarm])
        self.assertTrue(results["db_down"]["live"])
        self.assertEqual(results["db_down"]["readiness"], "NOT_READY")
        self.assertEqual(results["queue_down"]["readiness"], "NOT_READY")
        self.assertEqual(results["optional_down"]["readiness"], "DEGRADED")
        self.assertEqual(results["optional_down"]["alerts"], ["BACKGROUND"])
        self.assertEqual(results["recovered"], results["healthy"])
        self.assertEqual(results["healthy"]["alerts"], [])

    def test_thresholds_and_gaps(self):
        samples = [Minute(t, 100, 2, 1600) for t in range(60, 301, 60)]
        def observe(rows, backup_due=301, binlog_due=301):
            return evaluate(now=300, live=True, db=True, queue=True, optional=True, outbox_seconds=300,
                            backup_due=backup_due, binlog_due=binlog_due, tls_expires=300+14*86400,
                            operation="write", minutes=rows)
        self.assertEqual(observe(samples)["alerts"], [])
        for due in (300, 299, 0):
            with self.subTest(due=due):
                self.assertEqual(observe(samples, backup_due=due)["alerts"], ["BACKUP_MISSING"])
                self.assertEqual(observe(samples, binlog_due=due)["alerts"], ["BINLOG_MISSING"])
                self.assertEqual(observe(samples, backup_due=due, binlog_due=due)["alerts"],
                                 ["BACKUP_MISSING", "BINLOG_MISSING"])
        self.assertEqual(observe(iter(samples)), observe(samples))
        with self.assertRaises(ValueError):
            observe(iter(samples + samples))
        with self.assertRaises(ValueError):
            observe(iter(samples[:-1]+[Minute(300, 1, 2, 10)]))
        self.assertEqual(observe(samples[:-1]+[Minute(300, 100, 99, 10000)])["alerts"], [])
        for i, minute in enumerate(samples):
            with self.subTest(missing=minute.end):
                empty = Minute(minute.end, 0, 0, 0)
                status = observe(samples[:i] + [empty] + samples[i+1:])
                self.assertEqual(status["alerts"], ["NO_TRAFFIC"])
                self.assertTrue(status["live"])
                self.assertEqual(status["readiness"], "NOT_READY")
        for replacement in ([], [samples[0]], [Minute(300, 1, 2, 50)], [Minute(300, True, 0, 0)]):
            with self.assertRaises(ValueError):
                observe(samples[:-1] + replacement)


class BundleTests(unittest.TestCase):
    def test_pin_precedes_build_or_network(self):
        with patch.dict("os.environ", {"SAURES_E1_TRUST_SHA256": ""}), patch("e1_review.collect") as collect:
            with self.assertRaises(ValueError):
                e1_review.verify("a" * 40, check.GATES)
            collect.assert_not_called()

    def test_postconditions_and_independent_review_required(self):
        candidate = {check.E1: {"test_ids": ["AT-01-01"], "early_contracts": ["SUP-01"],
                                "w1": [{"related": ["DD-44"]}]}}
        row = dict(status="PASS", independent="PASS", implementation="test", test="unit",
                   expected="refusal", actual="refusal", evidence="tests#unit")
        reports = {"tests.md": b"## unit\nPASS"}
        cases = dict.fromkeys(["AT-01-01", "SUP-01", "DD-44"], row)
        e1_review.coverage(candidate, cases, reports)
        for key in cases:
            with self.assertRaises(ValueError):
                e1_review.coverage(candidate, {k: v for k, v in cases.items() if k != key}, reports)
            for override in (dict(status="PARTIAL"), dict(independent="REVIEW_PENDING"), dict(actual=" "),
                             dict(evidence="tests#unknown"), dict(evidence="no-file#unit"),
                             dict(evidence=None), dict(evidence=1), dict(evidence=["tests#unit"]),
                             dict(evidence="tests#unit\r"), dict(evidence="tests# unit")):
                with self.assertRaises(ValueError):
                    e1_review.coverage(candidate, {**cases, key: dict(row, **override)}, reports)
        for section in (b"<!--\n## unit\nPASS\n-->", b"    ## unit\n    PASS", b"## unit\n\tPASS",
                        b"```md\n## unit\nPASS\n```", b"~~~~\n## unit\nPASS\n~~~~",
                        b"## unit\n  ### next\nPASS", b"## unit\n   ## next\nPASS",
                        b"## unit\n<!-- empty -->", b"## unit", b"## unit\n \n## other\nPASS", b"## unit\nPASS\n## unit\nPASS"):
            with self.subTest(section=section), self.assertRaises(ValueError):
                e1_review.coverage(candidate, cases, {"tests.md": section})

    def test_expired_or_future_ci(self):
        revision = "a"*40
        repo = dict(full_name=ci.REPO, private=True)
        run = dict(id=12, repository=repo, head_repository=repo, event="push", head_branch=ci.BRANCH,
                   head_sha=revision, path=ci.WORKFLOW, status="completed", conclusion="success", run_attempt=1)
        for days in (-15, 1):
            t = (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()
            with patch.object(ci, "github", return_value=dict(run, created_at=t, updated_at=t)), \
                    self.assertRaisesRegex(ValueError, "Expired or future CI"):
                ci.check_ci({"revision": revision}, 12, {}, plan_hash="test")

    def test_cli_does_not_expose_local_failures(self):
        args = ["check.py", "--revision", "a"*40, "--require-gate", check.E1, "--e1-bundle", "unused"]
        with patch("sys.argv", args), patch("sys.stderr") as err, patch("sys.stdout") as out, \
                patch.object(e1_review, "verify", side_effect=build.local.Blocked("private diagnostic")):
            self.assertEqual(check.main(), 2)
            self.assertNotIn("private diagnostic", str(err.write.call_args_list))
            out.write.assert_not_called()


class SyntheticBundleTests(unittest.TestCase):
    """In-memory external dependencies and temporary synthetic files only."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.rev, tree = "a"*40, "b"*40
        candidate = {"revision": self.rev, "tree": tree,
                     check.E1: {"test_ids": ["AT"], "early_contracts": [], "w1": []}}
        self.image = dict(image="sha256:" + "1"*64, base=build.BASE, source_sha256="c"*64, pip_check=True,
                          tests=dict(passed=109, skipped=0), platform="linux/amd64", network="none")
        self.build = dict(candidate, local_build=self.image, inputs_sha256={"test": ci.sha(b"input")})
        self.files = {key+".md": f"# PASS {key}\n{self.rev}\n{self.image['image']}\n## unit\nOK".encode()
                      for key in e1_review.REPORTS}
        self.files["build.json"] = ci.encode(self.build)
        self.files["cases.json"] = ci.encode({"AT": dict(status="PASS", independent="PASS", test="unit",
            implementation="test", expected="OK", actual="OK", evidence="tests#unit")})
        self.live = dict(run_id=42, attempt=1)
        plan = dict(tree=tree, foundation={"run_id": e1.RUN, "import_allowed": False})
        self.manifest = dict(plan, revision=self.rev, gate=check.E1, mandatory_blockers=[], open_high_or_critical=[],
                             verdict="REVIEW_PASS", ci=self.live.copy())
        source = self.root/"input"
        source.write_bytes(b"input")
        self.enterContext(patch.dict("os.environ", {"SAURES_E0_TRUST_SHA256": "f"*64}))
        self.enterContext(patch.object(e1, "inspect", return_value=plan))
        self.replay = self.enterContext(patch.object(e1, "replay", return_value=plan["foundation"].copy()))
        self.enterContext(patch.object(e1_review, "collect", return_value=candidate))
        self.enterContext(patch.object(e1_review, "checkout", return_value=tree))
        self.lookup = self.enterContext(patch.object(e1_review, "inventory", return_value=self.live))
        self.enterContext(patch.object(build.local, "input_files", return_value={"test": source}))
        self.enterContext(patch.object(build.local, "source_hash", return_value=self.image["source_sha256"]))
        self.rebuilt = dict(self.image, image="sha256:"+"2"*64)
        self.builder = self.enterContext(patch.object(build, "build", return_value={"local_build": self.rebuilt}))
        engine = self.enterContext(patch.object(build, "local_builder")).return_value
        self.original = dict(Id=self.image["image"], RootFS=["layer"], Config={"User": "frappe"})
        self.copy = dict(self.original, Id=self.rebuilt["image"])
        engine.image.side_effect = {self.original["Id"]: self.original, self.copy["Id"]: self.copy}.__getitem__

    def verify(self, **changes):
        for name, data in self.files.items():
            (self.root/name).write_bytes(data)
        self.manifest["sha256"] = {k: ci.sha(v) for k, v in self.files.items()}
        raw = ci.encode(dict(self.manifest, **changes))
        (self.root/"manifest.json").write_bytes(raw)
        with patch.dict("os.environ", {"SAURES_E1_TRUST_SHA256": ci.sha(raw)}):
            return e1_review.verify(self.rev, self.root)

    def test_no_operational_permission(self):
        result = self.verify()
        self.assertIs(result["dependent_operations_blocked"], True)
        for key in ("promotion_allowed", "deployment_allowed", "import_allowed"):
            self.assertIs(result[key], False)

    def test_bad_bundle_rejected_before_rebuild(self):
        for change in (dict(revision="wrong"), dict(tree="wrong"), dict(mandatory_blockers=["B01"]),
                       dict(open_high_or_critical=["HIGH"]), dict(verdict="REVIEW_PENDING"), dict(ci={"run_id": True}),
                       dict(foundation=dict(self.manifest["foundation"], import_allowed=0))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.verify(**change)
        bad_tests = dict(self.image, tests=dict(passed=109, skipped=False))
        for change in ({"cases.json": b"[]\n"}, {"audit.md": self.files["qa.md"]}, {"qa.md": b""},
                       {"build.json": b'{"local_build":null,' + self.files["build.json"][1:]},
                       {"build.json": ci.encode(dict(self.build, inputs_sha256={}))},
                       {"build.json": ci.encode(dict(self.build, local_build=bad_tests))}):
            with self.subTest(file=next(iter(change))), patch.dict(self.files, change), self.assertRaises(ValueError):
                self.verify()
        self.builder.assert_not_called()
        self.lookup.assert_not_called()

    def test_rebuild_and_attempt_must_match(self):
        for key in ("Id", "RootFS", "Config"):
            with self.subTest(key=key), patch.dict(self.copy, {key:"changed"}), self.assertRaisesRegex(ValueError, "Build mismatch"):
                self.verify()
        for attempt in (True, 2):
            with patch.dict(self.live, attempt=attempt), self.assertRaisesRegex(ValueError, "CI or checkout"):
                self.verify()

    def test_changes_during_review(self):
        with patch.dict(self.replay.return_value, run_id=999), self.assertRaisesRegex(ValueError, "Predecessor"):
            self.verify()

        def replace_report(*args):
            (self.root/"audit.md").write_bytes(b"changed")
            return self.live
        self.lookup.side_effect = replace_report
        with self.assertRaisesRegex(ValueError, "Evidence changed"):
            self.verify()
