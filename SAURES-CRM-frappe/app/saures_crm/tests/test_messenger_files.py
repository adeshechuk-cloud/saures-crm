from importlib.util import find_spec
from io import BytesIO
import logging
import select
import subprocess
from unittest import SkipTest, TestCase
from unittest.mock import patch

if not find_spec("frappe"):
    raise SkipTest("Run in the Frappe image")

import frappe
from PIL import Image
from saures_crm import attachment_decoder as decoder, attachment_validation, bots, messenger_files


class AttachmentTests(TestCase):
    @classmethod
    def setUpClass(cls):
        decoder.prepare()
        if not decoder._ready and not select.select([decoder._control], [], [], 185)[0]:
            raise AssertionError("Decoder bootstrap failed")

    def test_unavailable_decoder_blocks_files(self):
        for error in (TimeoutError(), OSError(), MemoryError()):
            with self.subTest(error=error), patch.object(decoder, "validate", side_effect=error):
                with self.assertRaisesRegex(frappe.ValidationError, "Проверка вложения недоступна"):
                    messenger_files.validate("test.pdf", b"%PDF-")

    def test_decoder_failures_are_not_format_rejections(self):
        for error in (MemoryError(), ImportError(), OSError(12, "memory")):
            with self.subTest(error=error), patch.object(attachment_validation, "decode", side_effect=error):
                self.assertEqual(attachment_validation.check_file(None, "image/png"), 2)

    def test_pdf_and_truncation(self):
        from pypdf import PdfWriter

        output = BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(width=72, height=72)
        writer.write(output)
        raw = output.getvalue()
        self.assertEqual(messenger_files.validate("test.pdf", raw)[1], raw)
        with self.assertRaisesRegex(frappe.ValidationError, "Содержимое") as rejected:
            messenger_files.validate("test.pdf", raw[:-5])
        self.assertIsInstance(rejected.exception.__context__, subprocess.CalledProcessError)
        self.assertEqual(rejected.exception.__context__.returncode, 1)

    def test_mp3_after_preparation(self):
        # Different sample rate from the bootstrap. A truncated final packet
        # must fail even if the preceding frames decode without errors.
        raw = (b"\xff\xfb\x94\x00" + bytes(380)) * 5
        pid = decoder._server.pid
        for data in (raw, raw[:-1], raw):
            if data == raw:
                self.assertEqual(messenger_files.validate("audio.mp3", data)[1], data)
            else:
                with self.assertRaisesRegex(frappe.ValidationError, "Содержимое") as rejected:
                    messenger_files.validate("audio.mp3", data)
                self.assertIsInstance(rejected.exception.__context__, subprocess.CalledProcessError)
                self.assertEqual(rejected.exception.__context__.returncode, 1)
        self.assertEqual(decoder._server.pid, pid)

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
            with self.subTest(ext=ext), self.assertRaisesRegex(frappe.ValidationError, "Содержимое"):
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
