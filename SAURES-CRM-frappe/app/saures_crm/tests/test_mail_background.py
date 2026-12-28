from importlib.util import find_spec
from unittest import SkipTest, TestCase
from unittest.mock import call, patch

if not find_spec("frappe"):
    raise SkipTest("Run mail tests in the Frappe CRM image")

from saures_crm import mail


class MailBackgroundTests(TestCase):
    def test_bad_account_does_not_stop_next_sync(self):
        with (patch.object(mail, "frappe") as frappe, patch.object(mail.mail_accounts, "_admin"),
              patch.object(mail, "process_queue"), patch.object(mail, "sync") as sync):
            frappe.conf = {}
            frappe.get_all.return_value = ["broken", "healthy"]
            sync.side_effect = [ValueError("invalid account"), {"count": 1}]
            mail.background_tick()

            frappe.get_all.assert_called_once_with(
                mail.mail_accounts.ACCOUNT,
                filters={"saures_responsible": ("is", "set"), "saures_enabled": 1, "saures_sync": 1},
                pluck="name", order_by="creation",
            )
            self.assertEqual(sync.call_args_list, [call("broken"), call("healthy")])
            self.assertEqual(frappe.db.method_calls, [call.rollback(), call.commit()])


class IncomingBatchTests(TestCase):
    def test_invalid_sender_between_valid_uids(self):
        from unittest.mock import MagicMock
        from saures_crm import mail_receive as inbox

        box = MagicMock(saures_uid="0", saures_validity="17", saures_since=None)
        client = MagicMock()
        client.select.return_value = ("OK", [b"3"])
        client.response.return_value = ("UIDVALIDITY", [b"17"])
        client.uid.return_value = ("OK", [b"1 2 3"])
        valid = b"From: sender@example.org\r\nSubject: test\r\n\r\ntext"
        db = MagicMock()
        with (patch.object(inbox.mail_transport, "imap") as connection,
              patch.object(inbox, "fetch", side_effect=[valid, b"Subject: broken\r\n\r\n", valid]),
              patch.object(inbox.frappe, "db", db),
              patch.object(inbox, "thread"), patch.object(inbox, "internal_write"),
              patch.object(inbox, "now_datetime"),
              patch.object(inbox.mail, "new_mail") as new_mail,
              patch.object(inbox.mail_accounts, "log_error") as log):
            connection.return_value.__enter__.return_value = client
            db.exists.return_value = False
            self.assertEqual(inbox.receive(box), {"count": 2, "skipped": 1})
            self.assertEqual(new_mail.return_value.insert.call_count, 2)
            log.assert_called_once_with(box, "receive", "rejected", uid=2, validity="17")
            self.assertEqual(box.db_set.call_args.args[0]["saures_uid"], 3)
