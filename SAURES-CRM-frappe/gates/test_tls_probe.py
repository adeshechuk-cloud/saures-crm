"""Offline tests by default. Run test_tls_probe.py --drill for ephemeral loopback TLS."""
import json
import ssl
import sys
import unittest
from unittest.mock import Mock, patch

import tls_probe

PONG = b'{"message":"pong"}'


class OfflineTest(unittest.TestCase):
    def test_ping(self):
        for status, body in [(302, PONG), (503, PONG), (200, b"{}"), (200, PONG + b" " * 1024)]:
            with self.subTest(status=status), self.assertRaises(ValueError):
                tls_probe.check_ping(Mock(status=status, length=0, read=Mock(return_value=body)))

    def test_truncated_pong(self):
        import http.client
        from io import BytesIO
        packet = b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n" + PONG
        with http.client.HTTPResponse(Mock(makefile=Mock(return_value=BytesIO(packet)))) as response:
            response.begin()
            with self.assertRaises(ValueError):
                tls_probe.check_ping(response)

    @patch("tls_probe.time.time", return_value=0)
    @patch("tls_probe.http.client.HTTPResponse")
    @patch("tls_probe.socket.create_connection")
    @patch("tls_probe.ssl.SSLContext")
    def test_threshold(self, context, connect, response, clock):
        client = context.return_value
        tls = client.wrap_socket.return_value.__enter__.return_value
        reply = response.return_value.__enter__.return_value
        reply.status, reply.read.return_value, reply.length = 200, PONG, 0
        for end, alert in [("Jan 15 00:00:00 1970 GMT", False), ("Jan 14 23:59:59 1970 GMT", True)]:
            tls.getpeercert.return_value = {"notAfter": end}
            self.assertIs(tls_probe.probe("ca.pem", 8443)["tls_lt_14d"], alert)
        self.assertEqual(client.minimum_version, ssl.TLSVersion.TLSv1_2)
        connect.assert_called_with(("127.0.0.1", 8443), timeout=5)


def drill():
    import subprocess
    import tempfile
    from http.server import BaseHTTPRequestHandler
    from pathlib import Path
    from socketserver import TCPServer
    from threading import Thread

    class Ping(BaseHTTPRequestHandler):
        def do_GET(self):
            valid = (self.path == "/api/method/ping" and
                     self.headers["Host"] == f"saures-qualification.localhost:{self.server.server_address[1]}")
            self.send_response_only(self.server.status if valid else 400)
            if self.server.status == 302:
                self.send_header("Location", "/")
            self.end_headers()
            self.wfile.write(PONG)

    def openssl(*args):
        subprocess.run(["openssl", *args], cwd=tmp, check=True, capture_output=True, timeout=15)

    def run(status, expected, trust="ca.pem"):
        with TCPServer(("127.0.0.1", 0), Ping) as server:
            server.status = status
            server.socket = context.wrap_socket(server.socket, server_side=True)
            server.timeout = 6
            worker = Thread(target=server.handle_request)
            worker.start()
            try:
                result = tls_probe.probe(tmp / trust, server.server_address[1])
            except (ssl.SSLCertVerificationError, ValueError) as error:
                result = type(error).__name__
            finally:
                worker.join(7)
            if isinstance(result, dict):
                if result["tls"] not in {"TLSv1.2", "TLSv1.3"} or result["tls_lt_14d"] is not expected:
                    raise AssertionError((result, expected))
            elif result != expected:
                raise AssertionError((result, expected))
            return result

    report = {"synthetic_only": True}
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        req = ["req", "-new", "-newkey", "rsa:2048", "-nodes"]
        for name in ("ca", "other"):
            openssl(*req, "-x509", "-days", "60", "-subj", f"/CN={name}", "-keyout", name + ".key",
                    "-out", name + ".pem", "-addext", "basicConstraints=critical,CA:TRUE")
        openssl(*req, "-subj", "/CN=synthetic", "-keyout", "leaf.key", "-out", "leaf.csr")
        for days, host in [(30, tls_probe.SITE), (7, tls_probe.SITE), (5, "wrong.localhost")]:
            (tmp / "ext").write_text(f"subjectAltName=DNS:{host}\n")
            openssl("x509", "-req", "-in", "leaf.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
                    "-set_serial", str(days), "-days", str(days), "-extfile", "ext", "-out", "leaf.pem")
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(tmp / "leaf.pem", tmp / "leaf.key")
            context.sni_callback = lambda _, name, ctx: (
                None if name == tls_probe.SITE else ssl.ALERT_DESCRIPTION_UNRECOGNIZED_NAME)
            if days == 30:
                report["healthy"] = run(200, False)
                report["redirect"] = run(302, "ValueError")
                report["unavailable"] = run(503, "ValueError")
                report["wrong_ca"] = run(200, "SSLCertVerificationError", "other.pem")
            elif days == 7:
                context.maximum_version = ssl.TLSVersion.TLSv1_2
                report["expiring"] = run(200, True)
            else:
                report["wrong_name"] = run(200, "SSLCertVerificationError")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    if sys.argv[1:] == ["--drill"]:
        drill()
    else:
        unittest.main()
