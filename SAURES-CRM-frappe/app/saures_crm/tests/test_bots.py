from importlib.util import find_spec
from unittest import SkipTest, TestCase
from unittest.mock import patch

if not find_spec("frappe"):
    raise SkipTest("Run in the Frappe image")

from saures_crm import bots


class BotTests(TestCase):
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
