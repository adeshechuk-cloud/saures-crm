"""Synthetic workflow control flow only. No Frappe installation, login or verification codes."""
from contextlib import redirect_stdout
import io
from itertools import accumulate
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import UUID

HERE = Path(__file__).resolve().parent
SCRIPT = "\n".join((HERE / f).read_text() for f in (
    "e1-migration-site.py", "e1-b01-read-latency.py", "e1-b01-workflow.py"))
TAG = "qa11deadbeef"
STAFF = TAG + "-staff@example.test"


class Workflow(unittest.TestCase):
    def prepare(self):
        self.ops = Mock()
        self.frappe = self.ops.connect.return_value
        self.db = self.frappe.db
        self.db.sql.return_value = [(0,)]
        self.db.exists.return_value = False
        self.db.count.return_value = 1
        self.db.get_value.side_effect = self.lookup
        self.frappe.get_doc.side_effect = self.document
        self.frappe.get_roles.side_effect = lambda name: (
            ["System Manager", "Sales Manager", "Sales User"] if name == STAFF else [])
        self.frappe.get_single.return_value.enable_two_factor_auth = 0
        self.frappe.twofactor.get_verification_method.return_value = "OTP App"
        self.frappe.twofactor.two_factor_is_enabled_for_.side_effect = lambda user: user.name != STAFF
        self.api = Mock(CP="Saures Counterparty", CREATION_RECEIPT="Saures Creation Receipt")
        self.api.site_gate.return_value = STAFF
        self.api.create_counterparty.return_value = dict(name="fixture", modified="initial", native_organization="org-id")
        self.api.update_counterparty.side_effect = self.update
        self.check = Mock(return_value=(self.ops, TAG))
        self.output = io.StringIO()

    def document(self, *args, **kwargs):
        if args:
            return SimpleNamespace(name=args[1])
        doc = Mock()
        doc.insert.return_value = SimpleNamespace(name=kwargs.get("role_name") or kwargs["email"])
        return doc

    def lookup(self, doctype, filters, field):
        call = self.api.create_counterparty.call_args
        key = call.kwargs["request_id"]
        if doctype == self.api.CREATION_RECEIPT:
            self.assertEqual(filters, dict(request_id=key, target_name="fixture", target_doctype=self.api.CP))
            self.assertEqual(field, "name")
            return key
        self.assertEqual((doctype, filters, field), ("CRM Organization", "org-id", "organization_name"))
        return call.args[0]["legal_name"]

    def update(self, name, modified, data):
        self.assertEqual(modified, "initial")
        row = dict(name=name, display_name=data["display_name"])
        self.api.list_counterparties.return_value = {"rows": [row]}
        self.api.get_counterparty.return_value = {"counterparty": row}
        return row

    def workflow(self):
        scope = {"__name__": "__main__", "open": lambda *_: io.StringIO()}
        exec(SCRIPT, scope)
        ticks = accumulate(step for n in range(25, 0, -1) for k in (1, 2, 3, 4)
                           for step in (1, n*k*1_000_000))
        ids = (UUID(int=n << 96, version=4) for n in range(26))
        scope.update(checked_site=self.check, perf_counter_ns=ticks.__next__, uuid4=ids.__next__)
        with patch.dict(sys.modules, {"frappe": self.frappe, "saures_crm.counterparty": Mock(api=self.api)}), \
                redirect_stdout(self.output):
            scope["workflow"]()
        return json.loads(self.output.getvalue())

    def test_counts_policy_and_nearest_rank(self):
        self.prepare()
        result = self.workflow()
        self.check.assert_called_once_with(True)
        self.ops.require_no_gateway.assert_called_once_with(self.frappe)
        self.frappe.set_user.assert_called_once_with(STAFF)
        self.api.check_staff.assert_called_once_with(STAFF)
        self.assertEqual(result["role_policy"], dict(role_applied=True, roles_match=True, policy_enabled=False,
                                                     otp_app=True, staff_role_mfa=False))
        self.assertTrue(result["rolled_back"])
        self.assertFalse(result["full_nfr"])
        calls = self.api.create_counterparty.call_args_list
        self.assertEqual(len(calls), 50)
        self.assertEqual(calls[::2], calls[1::2])
        self.assertEqual(len({c.kwargs["request_id"] for c in calls}), 25)
        self.assertEqual(self.db.get_value.call_count, 50)
        self.db.exists.assert_any_call(self.api.CREATION_RECEIPT, calls[-1].kwargs["request_id"])
        self.db.exists.assert_any_call("CRM Organization", "org-id")
        self.assertEqual(self.db.rollback.call_count, 27)
        self.db.commit.assert_not_called()
        self.frappe.destroy.assert_called_once()
        for k, op in enumerate(("create", "retry", "edit", "search"), 1):
            self.assertEqual(result["timings"][op], dict(attempts=25, samples=25, errors=0,
                                                       p50_ms=13*k, p95_ms=24*k, p99_ms=25*k))
        self.assertNotIn(TAG, self.output.getvalue())

    def rejected(self, message):
        with self.assertRaisesRegex(RuntimeError, message):
            self.workflow()
        self.assertEqual(self.output.getvalue(), "")
        self.db.commit.assert_not_called()
        self.frappe.destroy.assert_called_once()

    def test_failed_or_duplicate_retry(self):
        for retry, count in ((RuntimeError("Retry failed"), 1), ({"name": "other"}, 1), ({"name": "fixture"}, 2)):
            with self.subTest(retry=retry, count=count):
                self.prepare()
                create = self.api.create_counterparty
                create.side_effect = [create.return_value, retry]
                self.db.count.return_value = count
                self.rejected("Retry failed|Duplicate after retry")
                self.assertEqual(create.call_count, 2)
                self.api.update_counterparty.assert_not_called()
                self.assertEqual(self.db.rollback.call_count, 3)

    def test_wrong_receipt_or_organization(self):
        for wrong in ("Saures Creation Receipt", "CRM Organization"):
            with self.subTest(wrong=wrong):
                self.prepare()
                self.db.get_value.side_effect = lambda dt, *args: "other" if dt == wrong else self.lookup(dt, *args)
                self.rejected("Missing linked record")
                self.api.update_counterparty.assert_not_called()
                self.assertEqual(self.db.rollback.call_count, 3)

    def test_incomplete_rollback(self):
        for remaining in ("Role", "User", "Saures Counterparty", "Saures Creation Receipt", "CRM Organization"):
            with self.subTest(remaining=remaining):
                self.prepare()
                self.db.exists.side_effect = lambda kind, key: self.db.rollback.called and kind == remaining
                self.rejected("Role fixture persisted|Transaction persisted")
                self.assertEqual(self.db.rollback.call_count, 2 if remaining in ("Role", "User") else 3)

    def test_destroy_after_last_rollback_failure(self):
        self.prepare()
        self.db.rollback.side_effect = [None]*26 + [RuntimeError("Rollback failed")]
        self.rejected("Rollback failed")
        self.assertEqual(self.db.rollback.call_count, 27)

    def test_role_policy_failure_stops_before_edits(self):
        self.prepare()
        self.frappe.twofactor.two_factor_is_enabled_for_.side_effect = lambda _: False
        self.rejected("Native role policy not applied")
        self.assertEqual(self.db.rollback.call_count, 2)
        self.api.create_counterparty.assert_not_called()

    def test_autocommit_rejected_before_fixtures(self):
        self.prepare()
        self.db.sql.return_value = [(1,)]
        self.rejected("Autocommit is enabled")
        self.frappe.get_doc.assert_not_called()
        self.api.create_counterparty.assert_not_called()


if __name__ == "__main__":
    unittest.main()
