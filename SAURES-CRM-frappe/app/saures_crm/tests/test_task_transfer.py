"""Exercise transfer RPCs on isolated in-memory documents, without a Frappe site."""
from datetime import datetime, timedelta
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from saures_crm.counterparty.install import SYNTHETIC_SITE


SOURCE = "old@example.com"
TARGET = "new@example.com"
TASK = "CRM Task"
VERSION = datetime(2026, 12, 31, 10, 20, 30, 123456)


def throw(message, exc=ValueError, **kwargs):
    raise exc(message)


class Document(SimpleNamespace):
    def __init__(self, **values):
        super().__init__(**values)
        self.check_permission = Mock()
        self.save = Mock(side_effect=self._save)

    def _save(self):
        self.modified += timedelta(seconds=1)
        return self


class TaskTransferTests(TestCase):
    def setUp(self):
        self.actor_roles = ["System Manager"]
        self.users = {
            name: Document(name=name, full_name=name, user_type="System User", enabled=enabled)
            for name, enabled in ((SOURCE, 0), (TARGET, 1))
        }
        self.tasks = {}
        self.locks = []
        self.methods = {}

        def whitelist(**options):
            def register(fn):
                self.methods[fn.__name__] = options.get("methods")
                return fn
            return register

        def check_staff(name):
            if not self.users[name].enabled:
                raise PermissionError(name)

        def roles(user=None):
            return ["Sales User"] if user in self.users else self.actor_roles

        self.frappe = SimpleNamespace(
            local=SimpleNamespace(site=SYNTHETIC_SITE), conf={"saures_catalog_test_mode": 1, "saures_b01": 1},
            session=SimpleNamespace(user="Administrator"), whitelist=whitelist,
            get_roles=roles, get_doc=self.get_doc, get_list=Mock(), throw=throw,
            PermissionError=PermissionError, ValidationError=ValueError, DoesNotExistError=LookupError,
        )
        self.api = SimpleNamespace(
            STAFF={"Sales Manager", "Sales User", "System Manager"},
            site_gate=Mock(return_value="Administrator"), require_permission=Mock(),
            parse=lambda fn, *args, **kwargs: fn(*args, **kwargs), check_staff=check_staff,
        )
        modules = {
            "frappe": self.frappe,
            "saures_crm.counterparty.api": self.api,
            "saures_crm.tasks": SimpleNamespace(TASK=TASK, CLOSED_STATUSES=("Done", "Canceled")),
        }
        path = Path(__file__).parents[1] / "saures_crm" / "task_transfer.py"
        spec = importlib.util.spec_from_file_location("saures_crm.task_transfer", path)
        self.rpc = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, modules):
            spec.loader.exec_module(self.rpc)

    def get_doc(self, doctype, name, *, for_update=False):
        if for_update:
            self.locks.append((doctype, name))
        docs = {"User": self.users, TASK: self.tasks}[doctype]
        if name not in docs:
            raise LookupError(name)
        return docs[name]

    def add(self, name, status="Todo", assignee=SOURCE):
        self.tasks[name] = Document(name=name, title="Work " + name, modified=VERSION, owner="author",
                                    status=status, assigned_to=assignee)
        return {"name": name, "modified": str(VERSION)}

    def test_disabled_source_and_repeat(self):
        items = [self.add("A")]
        first = self.rpc.transfer(SOURCE, TARGET, json.dumps(items))
        self.assertEqual((first["moved"], first["already"], first["conflicts"]), (1, 0, 0))
        task = self.tasks["A"]
        self.assertEqual((task.assigned_to, task.owner, task.status), (TARGET, "author", "Todo"))
        task.check_permission.assert_any_call("write")
        self.assertEqual(self.locks, [("User", TARGET), ("User", SOURCE), (TASK, "A")])
        repeated = self.rpc.transfer(SOURCE, TARGET, items)
        self.assertEqual((repeated["moved"], repeated["already"], repeated["conflicts"]), (0, 1, 0))
        task.save.assert_called_once_with()

    def test_numeric_document_name_round_trips_as_text(self):
        self.add("123")
        self.tasks["123"].name = 123
        self.frappe.get_list.return_value = [self.tasks["123"]]
        preview = self.rpc.preview(SOURCE, TARGET)
        self.assertEqual(preview["items"][0]["name"], "123")
        result = self.rpc.transfer(SOURCE, TARGET, json.dumps(preview["items"]))
        self.assertEqual(result["moved"], 1)

    def test_mixed_batch_only_moves_current_open_task(self):
        items = [self.add("late"), self.add("done", "Done"), self.add("canceled", "Canceled"),
                 self.add("other", assignee="other@example.com"), self.add("active")]
        self.tasks["late"].modified += timedelta(microseconds=1)
        result = self.rpc.transfer(SOURCE, TARGET, items)
        self.assertEqual((result["moved"], result["already"], result["conflicts"]), (1, 0, 4))
        self.assertCountEqual(result["conflict_names"], ["late", "done", "canceled", "other"])
        self.assertEqual(self.tasks["active"].assigned_to, TARGET)
        for name in ("late", "done", "canceled", "other"):
            self.tasks[name].save.assert_not_called()
        self.assertEqual([n for dt, n in self.locks if dt == TASK], sorted(self.tasks))

    def test_transfer_requires_post(self):
        self.assertEqual(list(self.methods["transfer"]), ["POST"])

    def test_manager_only(self):
        self.actor_roles = ["Sales User"]
        for func, args in [(self.rpc.employees, ()), (self.rpc.preview, (SOURCE, TARGET)),
                           (self.rpc.transfer, (SOURCE, TARGET, [self.add("A")]))]:
            with self.subTest(func=func.__name__), self.assertRaises(PermissionError):
                func(*args)
        self.assertFalse(self.locks)
        self.frappe.get_list.assert_not_called()

    def test_synthetic_site_required(self):
        self.frappe.local.site = "other.localhost"
        with self.assertRaises(PermissionError):
            self.rpc.transfer(SOURCE, TARGET, [self.add("A")])
        self.assertFalse(self.locks)

    def test_task_write_permission_required(self):
        item = self.add("A")
        task = self.tasks["A"]
        task.check_permission.side_effect = [None, PermissionError()]
        with self.assertRaises(PermissionError):
            self.rpc.transfer(SOURCE, TARGET, [item])
        task.check_permission.assert_any_call("write")
        task.save.assert_not_called()

    def test_removed_task_reports_conflict_without_a_name(self):
        missing = {"name": "gone", "modified": str(VERSION)}
        result = self.rpc.transfer(SOURCE, TARGET, [missing])
        self.assertEqual((result["conflicts"], result["moved"], result["conflict_names"]), (1, 0, []))

    def test_disabled_target_refused(self):
        self.users[TARGET].enabled = 0
        with self.assertRaises((ValueError, PermissionError)):
            self.rpc.transfer(SOURCE, TARGET, [self.add("A")])
        self.tasks["A"].save.assert_not_called()

    def test_invalid_batch_rejected_before_save(self):
        item = self.add("A")
        for invalid in ([], [item, item], "bad JSON", [{"name": "A"}], [dict(item, status="Done")],
                        [{"name": str(i), "modified": str(VERSION)} for i in range(51)]):
            with self.subTest(size=len(invalid)), self.assertRaises(ValueError):
                self.rpc.transfer(SOURCE, TARGET, invalid)
        self.tasks["A"].save.assert_not_called()

    def test_preview_lists_first_page_and_scoped_total_without_writes(self):
        for i in range(50):
            self.add("T%02d" % i)
        self.frappe.get_list.side_effect = [list(self.tasks.values()), [SimpleNamespace(total=58)]]
        result = self.rpc.preview(SOURCE, TARGET)
        self.assertEqual(result["total"], 58)
        self.assertEqual(len(result["items"]), 50)
        self.assertEqual(result["items"][0], {"name": "T00", "title": "Work T00", "modified": str(VERSION)})
        page, count = self.frappe.get_list.call_args_list
        self.assertEqual(page.kwargs["limit_page_length"], 50)
        self.assertEqual(page.kwargs["filters"], count.kwargs["filters"])
        self.assertEqual(page.kwargs["filters"]["assigned_to"], SOURCE)
        op, statuses = page.kwargs["filters"]["status"]
        self.assertEqual(op, "not in")
        self.assertCountEqual(statuses, ["Done", "Canceled"])
        self.assertFalse(self.locks)
        for task in self.tasks.values():
            task.save.assert_not_called()

    def test_synthetic_outside_b01_is_rejected(self):
        self.frappe.conf.pop("saures_b01")
        with self.assertRaises(PermissionError):
            self.rpc.preview(SOURCE, TARGET)
        self.frappe.get_list.assert_not_called()

    def test_employee_options_and_disabled_source(self):
        self.frappe.get_list.return_value = list(self.users.values()) + [
            Document(name="visitor@example.com", full_name="Visitor", enabled=1)]
        self.frappe.get_roles = lambda user: [] if user == "visitor@example.com" else ["System Manager"]
        options = self.rpc.employees()["items"]
        self.assertEqual([(row["name"], row["enabled"]) for row in options], [(SOURCE, 0), (TARGET, 1)])
        filters = self.frappe.get_list.call_args.kwargs["filters"]
        self.assertEqual(filters["user_type"], "System User")
        self.assertEqual(filters["name"][0], "not in")
        self.assertCountEqual(filters["name"][1], ["Administrator", "Guest"])

    def test_same_and_builtin_accounts_rejected(self):
        for source, target in [(SOURCE, SOURCE.upper()), ("Guest", TARGET), (SOURCE, "Administrator")]:
            with self.subTest(source=source, target=target), self.assertRaises(ValueError):
                self.rpc.transfer(source, target, [self.add("A")])
        self.assertFalse(self.locks)

    def test_no_transfer_when_user_read_is_denied(self):
        self.users[TARGET].check_permission.side_effect = PermissionError
        with self.assertRaises(PermissionError):
            self.rpc.transfer(SOURCE, TARGET, [self.add("A")])
        self.tasks["A"].save.assert_not_called()

    def test_save_failure_propagates_for_native_rollback(self):
        item = self.add("A")
        self.tasks["A"].save.side_effect = RuntimeError("save failed")
        with self.assertRaisesRegex(RuntimeError, "save failed"):
            self.rpc.transfer(SOURCE, TARGET, [item])
