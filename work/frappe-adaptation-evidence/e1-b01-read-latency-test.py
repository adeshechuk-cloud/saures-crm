"""Only synthetic fixtures, a virtual clock and mocked in-process Frappe calls."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
SCRIPT = "\n".join((HERE / name).read_text() for name in ("e1-migration-site.py", "e1-b01-read-latency.py"))
TAG = "qa11deadbeef"
STAFF = TAG + "-staff@example.test"


class ReadLatency(unittest.TestCase):
    def setUp(self):
        self.ops = Mock()
        self.frappe = self.ops.connect.return_value
        self.api = Mock(STAFF={"Sales User", "System Manager", "Sales Manager"})
        self.api.site_gate.return_value = STAFF
        self.frappe.get_roles.return_value = list(self.api.STAFF)
        self.party = dict(display_name=TAG, name="synthetic-card")
        self.page = dict(rows=[self.party, dict(display_name=TAG+"-separate", name="other")], next_page=None)
        self.card = dict(counterparty=self.party, limit=50)
        self.api.list_counterparties.return_value = self.page
        self.api.get_counterparty.return_value = self.card
        self.check = Mock(return_value=(self.ops, TAG))
        self.output = io.StringIO()

    def measure(self):
        scope = {"__name__": "__main__"}
        exec(SCRIPT, scope)
        scope["checked_site"] = self.check
        def clock():
            n = self.api.list_counterparties.call_count
            return n * (n - 1) * 500_000 + self.api.get_counterparty.call_count * 250_000

        with patch.dict(sys.modules, {"saures_crm.counterparty": Mock(api=self.api)}), \
                patch("time.perf_counter_ns", clock), redirect_stdout(self.output):
            scope["read_latency"]()
        result = json.loads(self.output.getvalue())
        for marker in (TAG, "synthetic-card", "private-message"):
            self.assertNotIn(marker, self.output.getvalue())
        return result

    def test_staff_and_percentiles(self):
        result = self.measure()
        self.check.assert_called_once_with(True)
        self.ops.require_no_gateway.assert_called_once_with(self.frappe)
        self.frappe.set_user.assert_called_once_with(STAFF)
        self.api.check_staff.assert_called_once_with(STAFF)
        self.api.list_counterparties.assert_called_with(q=TAG, page=1)
        self.api.get_counterparty.assert_called_with(name=self.party["name"])
        for method in (self.api.list_counterparties, self.api.get_counterparty):
            self.assertEqual(method.call_count, 101)
        self.assertTrue(result["completed"])
        self.assertFalse(result["full_nfr"])
        self.assertEqual(result["list"], dict(attempts=100, samples=100, errors=0, p50_ms=50, p95_ms=95, p99_ms=99))
        self.assertEqual(result["card"]["p95_ms"], 0.25)
        self.frappe.db.rollback.assert_called_once()
        self.frappe.destroy.assert_called_once()

    def test_rejected_site_never_connects(self):
        self.check.side_effect = RuntimeError
        with self.assertRaises(RuntimeError):
            self.measure()
        self.ops.connect.assert_not_called()

    def test_wrong_role_stops_before_reads(self):
        self.frappe.get_roles.return_value = ["Website User"]
        with self.assertRaises(RuntimeError):
            self.measure()
        self.api.list_counterparties.assert_not_called()
        self.frappe.db.rollback.assert_called_once()
        self.frappe.destroy.assert_called_once()

    def test_missing_fixture_stops_before_card(self):
        self.page["rows"].pop()
        with self.assertRaises(RuntimeError):
            self.measure()
        self.api.get_counterparty.assert_not_called()

    def test_bad_rows_and_exceptions_count_as_errors(self):
        self.api.list_counterparties.side_effect = [self.page, {"rows": []}] + [self.page]*99
        self.api.get_counterparty.side_effect = [self.card] + [PermissionError("private-message")]*100
        result = self.measure()
        self.assertFalse(result["completed"])
        self.assertEqual(result["list"], dict(attempts=100, samples=99, errors=1, p50_ms=51, p95_ms=96, p99_ms=100))
        self.assertEqual(result["card"], dict(attempts=100, samples=0, errors=100, p50_ms=None, p95_ms=None, p99_ms=None))
        self.frappe.destroy.assert_called_once()


if __name__ == "__main__":
    unittest.main()
