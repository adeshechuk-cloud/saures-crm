from datetime import datetime, timedelta
from importlib.util import find_spec
from unittest import SkipTest, TestCase
from unittest.mock import patch

if not find_spec("frappe"):
    raise SkipTest("Run in the Frappe image")

import frappe
from saures_crm import bots, messenger


class BotTests(TestCase):
    def test_business_connection_and_rights(self):
        response = dict(id="connection", user=dict(id=42, first_name="Owner", is_bot=False),
                        user_chat_id=42, date=1700000000, is_enabled=True, rights={"can_reply": True})
        with patch.object(bots, "exchange", return_value={"ok": True, "result": response}) as transport:
            self.assertEqual(bots.business_connection("synthetic", "connection"), ("42", True))
            self.assertEqual(transport.call_args.args[2:], ("getBusinessConnection",
                             {"business_connection_id": "connection"}))
            with self.assertRaises(bots.Failure):
                bots.business_connection("synthetic", "connection", "43")
            with self.assertRaises(bots.Failure):
                bots.business_connection("synthetic", "other")
            response["rights"] = {}
            self.assertEqual(bots.business_connection("synthetic", "connection"), ("42", False))
            response["is_enabled"] = False
            with self.assertRaises(bots.Failure) as failure:
                bots.business_connection("synthetic", "connection")
            self.assertTrue(failure.exception.revoked)

    def test_business_scope(self):
        msg = dict(business_connection_id="connection", message_id=3, date=1700000000, text="Hello",
                   chat={"id": 7, "type": "private"}, **{"from": {"id": 7}})
        self.assertIsNone(bots.event("Telegram", {"business_message": msg}))
        self.assertIsNone(bots.event("Telegram", {"message": msg}))
        self.assertIsNone(bots.event("Telegram", {"message": msg}, "connection", "42"))
        self.assertIsNone(bots.event("Telegram", {"business_message": msg}, "other", "42"))
        self.assertEqual(bots.event("Telegram", {"business_message": msg}, "connection", "42")["peer"], "7")
        msg["sender_business_bot"] = {"id": 77}
        self.assertIsNone(bots.event("Telegram", {"business_message": msg}, "connection", "42"))

    def test_business_receipt(self):
        result = dict(message_id=7, chat={"id": 42, "type": "private"}, date=1700000000,
                      business_connection_id="connection")
        with patch.object(bots, "exchange", return_value={"ok": True, "result": result}) as transport:
            self.assertEqual(bots.transmit("Telegram", "synthetic", "42", "hello", "", business_id="connection"), "7")
            self.assertEqual(transport.call_args.args[-1]["business_connection_id"], "connection")
            with self.assertRaises(bots.Failure) as error:
                bots.transmit("Telegram", "synthetic", "42", "hello", "", business_id="other")
            self.assertFalse(error.exception.rejected)

    def test_limits(self):
        with patch.object(bots, "exchange", return_value={
                "ok": False, "error_code": 429, "parameters": {"retry_after": 42}}):
            with self.assertRaises(bots.Failure) as failure:
                bots.batch("Telegram", "", "")
            self.assertEqual(failure.exception.retry, 42)
            self.assertTrue(failure.exception.rejected)

    def test_private_only(self):
        for chat in ("channel", "group", "supergroup"):
            self.assertIsNone(bots.event("Telegram", {"message": {"chat": {"type": chat}}}))
        self.assertIsNone(bots.event("MAX", {"update_type": "message_created",
                                           "message": {"recipient": {"chat_type": "chat"}}}))

    def test_target_mismatch(self):
        data = {"ok": True, "result": {"message_id": 1, "chat": {"id": 2}}}
        with patch.object(bots, "exchange", return_value=data):
            with self.assertRaises(bots.Failure) as failure:
                bots.transmit("Telegram", "", "1", "hello", "")
            self.assertFalse(failure.exception.rejected)

    def test_marker_and_offset(self):
        with patch.object(bots, "exchange", return_value={"marker": 42, "updates": []}) as transport:
            self.assertEqual(bots.batch("MAX", "synthetic", "41"), ([], "42"))
            self.assertEqual(transport.call_args.args[-1]["marker"], 41)
        with patch.object(bots, "exchange", return_value={"ok": True, "result": [{"update_id": 7}]}) as transport:
            self.assertEqual(bots.batch("Telegram", "", "7")[1], "8")
            self.assertEqual(transport.call_args.args[-1]["offset"], 7)

    def test_no_secret_in_errors(self):
        with patch.object(bots, "exchange", side_effect=TimeoutError("secret")):
            with self.assertRaises(bots.Failure) as failure:
                bots.identity("MAX", "secret")
            self.assertNotIn("secret", str(failure.exception))

    def test_error_in_success_response(self):
        with patch.object(bots, "exchange", return_value={"success": False, "code": "error"}):
            with self.assertRaises(bots.Failure):
                bots.identity("MAX", "synthetic")


class ScheduledBotTests(TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 27, 10)
        self.account = frappe._dict(channel="Telegram", name="a", enabled=1, verified=1, token="masked",
                                    cursor="10", retry_at=None, sync_failures=0)
        self.framework = self.enterContext(patch.object(messenger, "frappe"))
        self.framework.PermissionError = frappe.PermissionError
        self.framework.ValidationError = frappe.ValidationError
        self.framework.conf = {"saures_messenger_scheduler": 1, "saures_local_owner": "synthetic"}
        self.framework.db.get_single_value.return_value = 1
        self.enterContext(patch.object(messenger, "now_datetime", return_value=self.now))
        self.enterContext(patch.object(messenger, "_store"))
        self.enterContext(patch.object(messenger, "_ready", return_value="synthetic"))
        self.enterContext(patch.object(messenger, "_account", return_value=self.account))
        self.batch = self.enterContext(patch.object(bots, "batch", return_value=([], "11")))

    def test_gate(self):
        with patch.object(messenger, "_admin", side_effect=frappe.PermissionError):
            with self.assertRaises(frappe.PermissionError):
                messenger.tick()
        with patch.object(messenger, "_admin"):
            for key, value in (("disable_scheduler", 1), ("pause_scheduler", 1),
                               ("saures_messenger_scheduler", 0)):
                self.framework.conf[key] = value
                messenger.tick()
                self.framework.conf[key] = 1 - value
        self.framework.get_all.assert_not_called()
        self.batch.assert_not_called()
        self.framework.enqueue.assert_not_called()

    def test_queue_and_execution_gates(self):
        with patch.object(messenger, "_admin"):
            messenger.tick()
            kwargs = self.framework.enqueue.call_args.kwargs
            self.assertEqual(kwargs["queue"], messenger.SYNC_QUEUE)
            self.assertTrue(kwargs["deduplicate"])
            self.assertNotIn("synthetic", repr(kwargs))
            messenger.process_sync("old-site")
            self.framework.db.get_single_value.return_value = 0
            messenger.process_sync(kwargs["site_id"])
            self.framework.get_all.assert_not_called()

    def test_reconcile_requires_authorized_unknown_and_is_idempotent(self):
        doc = frappe._dict(name="op", status=messenger.UNKNOWN, operation="op", direction="out", actor="staff")
        with patch.object(messenger, "_message", return_value=(self.account, None, doc)), \
                patch.object(messenger, "_visible", return_value=True), patch.object(bots, "transmit") as transmit:
            self.framework.session.user = "other"
            with self.assertRaises(frappe.PermissionError):
                messenger.reconcile("op", "found")
            self.framework.session.user = "staff"
            with self.assertRaises(frappe.ValidationError):
                messenger.reconcile("op", "retry")
            self.assertEqual(messenger.reconcile("op", "found"), messenger.reconcile("op", "found"))
            self.assertEqual(doc.status, messenger.REVIEWED["found"])
            with self.assertRaises(messenger.api.SauresConflict):
                messenger.reconcile("op", "absent")
            messenger._store.assert_called_once_with(doc)
            transmit.assert_not_called()

    def test_retry_limit_and_provider_delay(self):
        self.batch.side_effect = bots.Failure("Ограничение", retry=3600)
        for attempt in range(1, 4):
            messenger._poll("a")
            self.assertEqual(self.account.sync_failures, attempt)
            self.assertEqual(self.account.retry_at, self.now + timedelta(hours=1))
            messenger._poll("a")
            self.assertEqual(self.batch.call_count, attempt)
            self.account.retry_at = self.now
        self.assertFalse(self.account.enabled)
        self.assertFalse(self.account.verified)
        self.assertEqual(self.account.cursor, "10")

    def test_batch_failure_rolls_back_and_next_account_runs(self):
        other = frappe._dict(self.account, name="b", channel="MAX")
        self.framework.get_all.side_effect = [[], ["a", "b"]]
        self.batch.side_effect = [([{}], "11"), ([], "22")]
        with patch.object(messenger, "_admin"), patch.object(messenger, "_account",
                side_effect=[self.account, self.account, other]), \
                patch.object(bots, "event"), patch.object(messenger, "_apply", side_effect=RuntimeError("secret")):
            messenger.process_sync(messenger._site_id())
        self.framework.db.rollback.assert_called_once()
        self.assertEqual(self.account.cursor, "10")
        self.assertNotIn("secret", self.account.error)
        self.assertEqual(other.cursor, "22")

    def test_inaccessible_rows_rotate_without_changing_state(self):
        self.framework.get_all.side_effect = [["pending"], ["disabled", "a"]]
        with patch.object(messenger, "_admin"), \
                patch.object(messenger, "_message", side_effect=frappe.PermissionError), \
                patch.object(messenger, "_account", side_effect=[frappe.PermissionError, self.account]):
            messenger.process_sync(messenger._site_id())
        self.assertEqual([call.args for call in self.framework.db.set_value.call_args_list], [
            (messenger.MESSAGE, "pending", "modified", self.now),
            (messenger.ACCOUNT, "disabled", "modified", self.now)])
        self.assertEqual(self.account.cursor, "11")
        self.assertEqual(self.framework.db.rollback.call_count, 2)
        self.batch.assert_called_once()

    def test_rotated_account_ignores_old_poll_failure(self):
        rotated = frappe._dict(self.account, modified=self.now)
        with patch.object(messenger, "_account", side_effect=[self.account, rotated]), \
                patch.object(messenger, "_sync", side_effect=RuntimeError):
            messenger._poll("a")
        self.framework.db.rollback.assert_called_once()
        messenger._store.assert_not_called()

    def test_lost_dialog_access_cancels_only_own_reservation(self):
        doc = frappe._dict(name="op")
        self.framework.new_doc.return_value = doc
        self.framework.get_doc.return_value = doc
        self.framework.db.get_value.return_value = None
        self.framework.session.user = "employee"
        with patch.object(messenger, "_dialog", return_value=(self.account, frappe._dict(cp=None))), \
                patch.object(messenger, "_message", side_effect=frappe.PermissionError), \
                patch.object(messenger.api, "parse", return_value="operation"), \
                patch.object(bots, "transmit") as transmit:
            result = messenger.send("dialog", "synthetic", "operation")
            self.assertEqual(result["status"], "Отменено")
            transmit.assert_not_called()

    def test_excessive_delay_fails_closed(self):
        self.batch.side_effect = bots.Failure("Ограничение", retry=10**30)
        messenger._poll("a")
        self.assertFalse(self.account.enabled)
        self.assertGreater(self.account.retry_at, self.now)

    def test_recovery_between_reservation_and_network(self):
        dialog = frappe._dict(cp=None)
        doc = frappe._dict(name="op")
        self.framework.new_doc.return_value = doc
        self.framework.db.get_value.return_value = None
        self.framework.session.user = "Administrator"
        self.framework.db.commit.side_effect = lambda: doc.update(status=messenger.UNKNOWN)
        with patch.object(messenger, "_dialog", return_value=(self.account, dialog)), \
                patch.object(messenger, "_message", return_value=(self.account, dialog, doc)), \
                patch.object(messenger.api, "parse", return_value="operation"), \
                patch.object(bots, "transmit") as transmit:
            result = messenger.send("dialog", "synthetic", "operation")
            self.assertEqual(result["status"], messenger.UNKNOWN)
            transmit.assert_not_called()

    def test_recovery_never_transmits(self):
        doc = frappe._dict(direction="out", status=messenger.PENDING)
        with patch.object(messenger, "_message", return_value=(self.account, None, doc)), \
                patch.object(bots, "transmit") as transmit:
            messenger._recover("op")
            self.assertEqual(doc.status, messenger.UNKNOWN)
            doc.status = "Принято провайдером"
            messenger._recover("op")
            self.assertEqual(doc.status, "Принято провайдером")
            transmit.assert_not_called()

    def test_synthetic_site_blocks_https(self):
        with patch.object(bots, "frappe") as framework, patch.object(bots, "_https") as https:
            framework.local.site = "saures-test.localhost"
            framework.conf = {"saures_messenger_network": 1}
            with self.assertRaises(bots.Failure):
                bots.exchange("MAX", "synthetic", "/updates", {})
            https.assert_not_called()


class ConsentTests(TestCase):
    def test_user_revocation_survives_regrant_and_queued_poll(self):
        from types import SimpleNamespace as Row
        from saures_crm import personal_telegram as personal

        role = Row(role="Sales User")
        user = Row(name="staff@example.invalid", enabled=1, user_type="System User", roles=[],
                   get_doc_before_save=lambda: Row(roles=[role]))
        account = Row(channel=personal.CHANNEL, enabled=1, verified=1, cursor="ready", retry_at=None)
        with (patch.object(personal, "allowed_site", return_value=True),
              patch.object(personal, "frappe") as framework,
              patch.object(messenger, "_account", return_value=account),
              patch.object(personal, "_read") as read):
            framework.db.get_values.return_value = [("personal",)]
            framework.db.set_value.side_effect = lambda dt, name, values: vars(account).update(values)
            personal.revoke_on_access_loss(user)
            user.roles = [role]
            personal.revoke_on_access_loss(user)
            personal._poll("personal")
            self.assertEqual((account.enabled, account.verified, account.cursor), (0, 0, "revoke"))
            framework.db.set_value.assert_called_once()
            read.assert_not_called()
