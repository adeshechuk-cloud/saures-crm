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
