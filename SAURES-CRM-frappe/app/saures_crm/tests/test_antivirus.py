from base64 import b64encode
from contextlib import contextmanager
from email.message import EmailMessage
from importlib.util import find_spec
from pathlib import Path
import socket
import struct
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
from unittest import SkipTest, TestCase
from unittest.mock import patch

if not find_spec("frappe"):
    raise SkipTest("Run in the Frappe image")

from saures_crm import antivirus, mail, messenger_files


@contextmanager
def simulator(verdict):
    received = []
    with TemporaryDirectory() as folder, socket.socket(socket.AF_UNIX) as server:
        path = str(Path(folder) / "clamd.sock")
        server.bind(path)
        server.listen()
        server.settimeout(3)

        def handle():
            with server.accept()[0] as client, client.makefile("rb") as stream:
                assert stream.read(10) == b"zINSTREAM\0"
                size, = struct.unpack(">I", stream.read(4))
                received.append(stream.read(size))
                assert stream.read(4) == bytes(4)
                client.sendall(verdict)

        thread = Thread(target=handle)
        thread.start()
        try:
            with patch.object(antivirus, "SOCKET", path):
                yield received
        finally:
            thread.join(4)
            assert not thread.is_alive()


class AntivirusTests(TestCase):
    def test_wire(self):
        data = b"synthetic sample"
        with simulator(b"stream: OK\0") as received:
            antivirus.scan(data)
        self.assertEqual(received, [data])
        for verdict in (b"stream: Synthetic FOUND\0", b"stream: ERROR\0", b"stream: OK",
                        b"stream: OK\0extra", b"", b"stream: OK\n", b"x" * 1024):
            with self.subTest(verdict=verdict), simulator(verdict) as received:
                with self.assertRaises(antivirus.Blocked):
                    antivirus.scan(data)
                self.assertEqual(received, [data])

    def test_unavailable(self):
        with patch.object(antivirus, "SOCKET", "/nonexistent/clamd.sock"):
            with self.assertRaises(antivirus.Blocked):
                antivirus.scan(b"test")
        with patch.object(antivirus.socket, "socket", side_effect=TimeoutError("private")):
            with self.assertRaises(antivirus.Blocked) as exc:
                antivirus.scan(b"test")
            self.assertNotIn("private", str(exc.exception))

    def test_threat_before_storage_and_transport(self):
        raw = b"synthetic threat"
        message = EmailMessage()
        message.set_content("Synthetic")
        message.add_attachment(raw, maintype="application", subtype="octet-stream", filename="test.txt")
        queue = SimpleNamespace(message=message.as_string())
        blocked = antivirus.Blocked("blocked")
        with (patch.object(antivirus, "scan", side_effect=blocked) as scan,
              patch.object(mail, "files", return_value=[]), patch.object(mail.frappe, "get_doc") as store,
              patch.object(mail.mail_transport, "smtp") as smtp, patch.object(mail.mail_accounts, "log_error")):
            with self.assertRaises(antivirus.Blocked):
                mail.save_attachment(None, "test.txt", raw)
            with self.assertRaises(antivirus.Blocked):
                messenger_files.outgoing("test.txt", b64encode(raw).decode())
            self.assertEqual(mail.transmit(queue, None), "Error")
            self.assertEqual(scan.call_count, 3)
            store.assert_not_called()
            smtp.assert_not_called()
