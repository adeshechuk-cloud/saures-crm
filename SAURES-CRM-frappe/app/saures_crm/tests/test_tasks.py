from datetime import datetime, timedelta
from importlib.util import find_spec
from unittest import SkipTest, TestCase
from unittest.mock import patch
from uuid import uuid4

if not find_spec("frappe"):
    raise SkipTest("Run task tests in the Frappe CRM image")

import frappe
from saures_crm import tasks


class Task(frappe._dict):
    def get_doc_before_save(self):
        return self.before

    def set(self, key, value):
        self[key] = value


class TaskTests(TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 27, 12)
        self.task = Task(status="Todo", assigned_to="synthetic@example.invalid",
                         due_date=self.now + timedelta(minutes=10), all_day=0,
                         custom_saures_reminder_minutes=15, custom_saures_request_id=str(uuid4()))

    def validate(self):
        def reject(message, error):
            raise error(message)

        with patch.object(frappe, "throw", reject), patch.object(tasks, "site_gate"), patch.object(tasks, "check_staff"), \
                patch.object(tasks, "now_datetime", return_value=self.now):
            tasks.validate_task(self.task)

    def test_create_requires_key_and_legacy_edit_does_not(self):
        self.task[tasks.KEY] = None
        with self.assertRaises(frappe.ValidationError):
            self.validate()
        self.task.before = self.task.copy()
        self.validate()
        self.assertIsNone(self.task[tasks.KEY])
        self.task[tasks.KEY] = str(uuid4())
        with self.assertRaises(tasks.SauresConflict):
            self.validate()

    def test_completion_and_reopen(self):
        self.task.status = "Done"
        self.task[tasks.COMPLETED] = datetime(2001, 1, 1)
        self.validate()
        self.assertEqual(self.task[tasks.COMPLETED], self.now)
        self.task.before = self.task.copy()
        self.task.status = "Todo"
        self.validate()
        self.assertIsNone(self.task[tasks.COMPLETED])

    def test_reminder_and_overdue_are_independent(self):
        with patch("crm.fcrm.doctype.crm_task.rules.get_system_timezone", return_value="UTC"), \
                patch("crm.fcrm.doctype.crm_task.rules._user_time_zone", return_value="Europe/Moscow"):
            due = tasks.TaskDue(self.task.assigned_to, self.now)
            self.assertEqual(tasks.pending_marker(self.task, due), "reminded_for")
            self.task.reminded_for = self.task.due_date
            self.assertIsNone(tasks.pending_marker(self.task, due))
            late = tasks.TaskDue(self.task.assigned_to, self.now + timedelta(minutes=11))
            self.assertEqual(tasks.pending_marker(self.task, late), tasks.OVERDUE)
            self.task[tasks.OVERDUE] = self.task.due_date
            self.assertIsNone(tasks.pending_marker(self.task, late))
            self.task.before = self.task.copy()
            self.task.due_date += timedelta(days=1)
            self.validate()
            self.assertIsNone(self.task.reminded_for)
            self.assertIsNone(self.task[tasks.OVERDUE])
            self.task.all_day = 1
            self.task.due_date = datetime(2026, 12, 27)
            self.assertIsNone(tasks.pending_marker(self.task, due))
            tomorrow = tasks.TaskDue(self.task.assigned_to, datetime(2026, 12, 27, 21))
            self.assertEqual(tasks.pending_marker(self.task, tomorrow), tasks.OVERDUE)
            for status in ("Done", "Canceled"):
                self.task.status = status
                self.assertIsNone(tasks.pending_marker(self.task, tomorrow))
