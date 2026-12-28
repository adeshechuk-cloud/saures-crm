from importlib.util import find_spec
from io import BytesIO
import logging
import subprocess
from unittest import SkipTest, TestCase
from unittest.mock import patch

if not find_spec("frappe"):
    raise SkipTest("Run in the Frappe image")

import frappe
from PIL import Image
from saures_crm import bots, messenger_files


class AttachmentTests(TestCase):
    def test_images(self):
        for format, extension in (("JPEG", ".jpg"), ("PNG", ".png")):
            image = BytesIO()
            Image.new("RGB", (8, 8)).save(image, format)
            raw = image.getvalue()
            filename = "test" + extension
            with self.subTest(format=format, truncated=False):
                try:
                    accepted = messenger_files.validate(filename, raw)
                except frappe.ValidationError as exc:
                    # The public validator deliberately suppresses decoder details.
                    raise AssertionError("Valid image rejected") from exc.__context__
                self.assertEqual(accepted[1], raw)
            with self.subTest(format=format, truncated=True):
                with self.assertRaises(frappe.ValidationError) as rejected:
                    messenger_files.validate(filename, raw[:10])
                # A timeout or a killed decoder must not count as a format rejection.
                cause = rejected.exception.__context__
                self.assertIsInstance(cause, subprocess.CalledProcessError)
                self.assertEqual(cause.returncode, 1)

    def test_minimum_signatures(self):
        samples = {"mp3": b"ID3", "pdf": b"%PDF-", "mp4": b"1234ftyp",
                   "webm": b"\x1a\x45\xdf\xa3", "wav": b"RIFF0000WAVE", "ogg": b"OggS"}
        for ext, raw in samples.items():
            with self.assertRaises(frappe.ValidationError):
                messenger_files.validate("test." + ext, raw)

    def test_no_debug_traffic(self):
        with patch.object(logging.getLogger("telegram.Bot"), "isEnabledFor", return_value=True):
            with patch.object(bots, "exchange") as exchange:
                with self.assertRaises(bots.Failure):
                    bots.identity("Telegram", "synthetic")
                exchange.assert_not_called()

    def test_max_upload_no_credentials(self):
        with patch.object(frappe, "conf", {}), patch.object(bots, "_network"), \
                patch.object(bots, "_https", return_value=b"{}") as https:
            bots.media("MAX", "https://fu.oneme.ru/api/upload.do?sig=synthetic", "synthetic_token_for_test",
                       upload=("test.txt", b"abc"))
            host, path, verb, headers, body, _ = https.call_args.args
            self.assertEqual((host, path, verb), ("fu.oneme.ru", "/api/upload.do?sig=synthetic", "POST"))
            self.assertNotIn("Authorization", headers)
            self.assertIn(b'name="data"', body)

    def test_telegram_multipart(self):
        with patch.object(frappe, "conf", {}), patch.object(bots, "_network"), \
                patch.object(bots, "_https", return_value=b"{}") as https:
            bots.exchange("Telegram", "123:" + "a" * 32, "sendDocument",
                          {"chat_id": 1, "document": ("test.txt", b"abc", "text/plain")})
            self.assertIn(b'name="document"', https.call_args.args[4])
            self.assertIn(b"abc", https.call_args.args[4])
