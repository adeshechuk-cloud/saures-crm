"""Local RES-02 simulation. Run with python -B. No Docker, DB or network."""
from datetime import datetime, timedelta
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch


class ProviderFailure(Exception):
    """Keep assertion failures distinct from a rejected provider request."""


class Doc(dict):
    __getattr__ = dict.get
    __setattr__ = dict.__setitem__


def messenger():
    root = Path(__file__).resolve().parents[2] / "SAURES-CRM-frappe/app/saures_crm"
    spec = importlib.util.spec_from_file_location("saures_crm.messenger", root / "saures_crm/messenger.py")
    module = importlib.util.module_from_spec(spec)
    stubs = {name: Mock() for name in (
        "frappe", "frappe.utils", "frappe.utils.password", "saures_crm.integration_log",
        "saures_crm.counterparty", "saures_crm.counterparty.archive", "saures_crm.mail_accounts",
        "saures_crm.telephony", "saures_crm.attachment_decoder", "saures_crm.bots", "saures_crm.tasks",
        "saures_crm.messenger_files", "saures_crm.personal_telegram")}
    stubs["saures_crm.integration_log"].post = lambda f: f
    with patch.dict(sys.modules, stubs), patch.object(sys, "path", [str(root), *sys.path]):
        spec.loader.exec_module(module)
    return module


class InterruptedSend(unittest.TestCase):
    def test_after_provider_ack(self):
        for channel in ("Telegram", "MAX"):
            with self.subTest(channel=channel):
                self.interrupt(channel)

    def interrupt(self, channel):
        m = messenger()
        account = Doc(name="account", channel=channel, enabled=True, verified=True,
                      get_password=lambda _: "local")
        dialog = Doc(name="dialog")
        staged = {}
        durable = {}
        db = m.frappe.db
        m.frappe.session.user = "operator"
        m.frappe.ValidationError = ValueError
        m.frappe.PermissionError = PermissionError
        m.api.SauresConflict = RuntimeError
        m.api.parse = lambda fn, value: value
        m.frappe.new_doc = lambda dt: Doc(name="message")
        m._dialog = lambda *args: (account, dialog)
        m._ready = lambda _: "local"
        m.messenger_files.outgoing = lambda *args: None
        m.now_datetime = lambda: datetime(2026, 12, 29, 10)

        def load(dt, name, **kw):
            self.assertEqual(dt, m.MESSAGE)
            row = staged.get(name, durable.get(name))
            self.assertIsNotNone(row, "missing stored reservation")
            return Doc(row)

        def lookup(dt, filters, fields, **kw):
            self.assertEqual(dt, m.MESSAGE)
            if not staged and not durable:
                return None
            current = load(dt, "message")
            for key, value in filters.items():
                if isinstance(value, list):
                    if current.get(key) not in value[1]:
                        return None
                elif current.get(key) != value:
                    return None
            return current if kw.get("as_dict") else current.name

        def store(doc):
            if doc.name != "message":
                return
            if doc.external_id == "accepted":
                raise OSError("interrupted before result write")
            staged[doc.name] = Doc(doc)

        def commit():
            durable.update({name: Doc(row) for name, row in staged.items()})
            staged.clear()

        at_send = []

        def provider(*args, **kw):
            # send() catches general exceptions from the provider. Assert outside it.
            reserved = Doc(durable.get("message", {}))
            at_send.append((bool(staged), reserved.status, reserved.operation, reserved.dialog))
            return "accepted"

        m.frappe.get_doc = load
        m._message = lambda name: (account, dialog, load(m.MESSAGE, name))
        db.get_value = lookup
        db.commit = commit
        db.rollback = staged.clear
        m._store = store
        m.bots.Failure = ProviderFailure
        m.bots.transmit = Mock(side_effect=provider)
        args = (dialog.name, "synthetic", "op-1")
        with self.assertRaisesRegex(OSError, "before result write"):
            m.send(*args)
        self.assertEqual(at_send, [(False, m.PENDING, "op-1", dialog.name)],
                         "missing committed reservation before provider call")
        db.rollback()
        current = lookup(m.MESSAGE, {"operation": "op-1"}, ["name", "status"], as_dict=True)
        self.assertEqual(current.status, m.PENDING)
        self.assertIsNone(current.external_id)
        m.now_datetime = lambda: current.stamp + timedelta(minutes=6)
        for status in (m.PENDING, m.UNKNOWN):
            self.assertEqual(m.send(*args)["status"], status)
            self.assertEqual(m.send_status(dialog.name, "op-1")["status"], status)
            with self.assertRaisesRegex(ValueError, "предыдущей отправки"):
                m.send(dialog.name, args[1], "op-2")
            with self.assertRaisesRegex(RuntimeError, "Конфликт"):
                m.send(dialog.name, "changed", "op-1")
            m._recover(current.name)
            db.commit()
        self.assertEqual(load(m.MESSAGE, current.name).status, m.UNKNOWN)
        self.assertEqual(m.reconcile(current.name, "found")["status"], m.REVIEWED["found"])
        db.commit()
        self.assertEqual(m.send(*args)["status"], m.REVIEWED["found"])
        m.bots.transmit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
