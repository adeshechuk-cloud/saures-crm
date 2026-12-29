"""Offline OBS-01. Exercise the real HTTP parser and collector with an in-memory stream."""
from http.client import HTTPException, HTTPResponse
from io import BytesIO
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

gap = runpy.run_path(str(Path(__file__).with_name("e1-obs-gap.py")))
window = gap["window"]
ping = gap["measure"].__globals__["ping"]
PONG = b'{"message":"pong"}'


def reply(body=PONG, extra=0, status=200):
    head = f"HTTP/1.1 {status} Test\r\nContent-Length: {len(body)+extra}\r\n\r\n"
    response = HTTPResponse(SimpleNamespace(makefile=lambda *_: BytesIO(head.encode() + body)))
    response.begin()
    return response


class Window(unittest.TestCase):
    def check_reply(self, response, *, lost=0, invalid=0, recovered=False):
        # Feed the actual status or exception to the 60-attempt virtual clock fixture.
        with patch("http.client.HTTPSConnection") as conn:
            conn.return_value.getresponse.return_value = response
            try:
                outcome, _ = ping(None)
            except HTTPException as exc:
                outcome = exc
            conn.return_value.close.assert_called_once()
        report, rows = window({350 if recovered else 355: outcome})
        self.assertEqual(report["assessment"]["readiness"], "READY" if recovered else "NOT_READY")
        self.assertEqual(report["assessment"]["alerts"], [] if recovered else ["LIVENESS"])
        self.assertEqual(report["transport_errors"], lost)
        self.assertEqual(report.get("invalid_replies", 0), invalid)
        self.assertEqual([row["requests"] for row in rows], [12]*4 + [12-lost])
        self.assertEqual(sum(row["errors_5xx"] for row in rows), 0)

    def test_allowed_replies(self):
        for response, expected in ((reply(PONG.ljust(1024)), 200), (reply(b"", status=503), 503)):
            with patch("http.client.HTTPSConnection") as conn:
                conn.return_value.getresponse.return_value = response
                self.assertEqual(ping(None)[0], expected)

    def test_truncated_pong(self):
        self.check_reply(reply(extra=1), lost=1)

    def test_trailing_data_beyond_limit(self):
        self.check_reply(reply(PONG.ljust(1024) + b"!"), invalid=1)

    def test_malformed_pong(self):
        self.check_reply(reply(b"{"), invalid=1)

    def test_duplicate_message(self):
        self.check_reply(reply(b'{"message":"error","message":"pong"}'), invalid=1)

    def test_duplicate_escaped_message(self):
        self.check_reply(reply(rb'{"message":"error","\u006dessage":"pong"}'), invalid=1)

    def test_redirect(self):
        self.check_reply(reply(status=302), invalid=1)

    def test_recovery(self):
        self.check_reply(reply(extra=1), lost=1, recovered=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
