import copy
import json
import unittest
from unittest.mock import patch

import build
import check
import e1
from monitoring import Minute, drill, evaluate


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
        self.assertEqual(results["recovered"], results["healthy"])
        self.assertEqual(results["healthy"]["alerts"], [])

    def test_thresholds_and_gaps(self):
        samples = [Minute(t, 100, 2, 1600) for t in range(60, 301, 60)]
        def observe(rows):
            return evaluate(now=300, live=True, db=True, queue=True, optional=True, outbox_seconds=300,
                            backup_due=300, binlog_due=300, tls_expires=300+14*86400, operation="write", minutes=rows)
        self.assertEqual(observe(samples)["alerts"], [])
        self.assertEqual(observe(iter(samples)), observe(samples))
        with self.assertRaises(ValueError):
            observe(iter(samples + samples))
        with self.assertRaises(ValueError):
            observe(iter(samples[:-1]+[Minute(300, 1, 2, 10)]))
        self.assertEqual(observe(samples[:-1]+[Minute(300, 100, 99, 10000)])["alerts"], [])
        self.assertEqual(observe(samples[:-1]+[Minute(300, 0, 0, 0)])["alerts"], ["NO_TRAFFIC"])
        for replacement in ([], [samples[0]], [Minute(300, 1, 2, 50)], [Minute(300, True, 0, 0)]):
            with self.assertRaises(ValueError):
                observe(samples[:-1] + replacement)


class BundleTests(unittest.TestCase):
    def test_pin_precedes_build_or_network(self):
        import e1_review
        with patch.dict("os.environ", {"SAURES_E1_TRUST_SHA256": ""}), patch("e1_review.collect") as collect:
            with self.assertRaises(ValueError):
                e1_review.verify("a" * 40, check.GATES)
            collect.assert_not_called()

    def test_postconditions_and_independent_review_required(self):
        import e1_review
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
                             dict(evidence="tests#unknown"), dict(evidence="no-file#unit")):
                with self.assertRaises(ValueError):
                    e1_review.coverage(candidate, {**cases, key: dict(row, **override)}, reports)
