"""Evaluate the desired behaviour on the working sources, with synthetic fixtures only."""
from pathlib import Path
import runpy
import unittest

collect = runpy.run_path(str(Path(__file__).with_name("e1-b01-acceptance.py")))["collect"]


class Acceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = collect()
        cls.cases = cls.report["cases"]

    def measured(self, key):
        case = self.cases[key]
        self.assertEqual(case["status"], "PARTIAL", case["actual"])
        return case["measurements"]

    def test_partial_evidence_grants_no_approval(self):
        self.assertEqual(set(self.cases), {"AT-28-04", "AT-31-07", "AT-33-10", "AT-34-02", "AT-34-05"})
        self.assertIs(self.report["synthetic"], True)
        self.assertEqual((self.report["status"], self.report["review"]), ("OPEN", "REVIEW_PENDING"))
        for flag in ("promotion_allowed", "deployment_allowed", "import_allowed"):
            self.assertIs(self.report[flag], False)
        for case in self.cases.values():
            self.assertEqual(case["independent"], "REVIEW_PENDING")
            self.assertTrue(all(case[key] for key in ("test", "implementation", "expected", "actual", "remaining")))

    def test_price_conflict_preserves_historical_rate(self):
        result = self.measured("AT-28-04")
        self.assertTrue(result["strict_refusal"] and result["original_unchanged"] and result["stale_refusal"])
        self.assertEqual((result["issues"], result["changes"]), (["conflict"], 0))
        self.assertEqual((result["historical_rate"], result["approved_rate"]), (100, "120.00"))

    def test_timezone_keeps_original_call_and_accepts_replay(self):
        result = self.cases["AT-31-07"]["measurements"]
        self.assertEqual(result["source_utc"], "2026-01-01T21:30:00")
        self.assertEqual(result["before_utc"], result["source_utc"])
        self.assertEqual(result["after_utc"], result["source_utc"])
        self.assertEqual(result["shift_s"], 0)
        self.assertIs(result["replayed"], True)
        self.assertEqual(result["recording_matches"], [True, True])
        self.assertEqual(self.cases["AT-31-07"]["status"], "PARTIAL")

    def test_expiry_unverified_and_renewed(self):
        expired = ["BACKUP_MISSING", "BINLOG_MISSING"]
        self.assertEqual(self.measured("AT-33-10"), [[], ["BINLOG_MISSING"], expired, expired, []])

    def test_http_metrics_and_alert_window(self):
        result = self.measured("AT-34-02")
        self.assertEqual((result["requests"], result["errors"]), (60, 5))
        self.assertEqual(result["latency_ms"], {"p50": 30, "p95": 57, "p99": 60})
        self.assertEqual(result["fields"], ["end", "errors_5xx", "p95_ms", "requests"])
        self.assertEqual((result["four_minutes_alerts"], result["alerts"]), ([], ["HTTP_5XX"]))

    def test_stopped_worker_with_past_success_and_outbox_age(self):
        baseline, stopped, lag, recovered = self.measured("AT-34-05")
        self.assertEqual((baseline["readiness"], baseline["alerts"]), ("READY", []))
        self.assertEqual((stopped["readiness"], stopped["alerts"]), ("DEGRADED", ["BACKGROUND"]))
        self.assertEqual(lag["alerts"], ["OUTBOX_LAG"])
        self.assertEqual(recovered, baseline)


if __name__ == "__main__":
    unittest.main()
