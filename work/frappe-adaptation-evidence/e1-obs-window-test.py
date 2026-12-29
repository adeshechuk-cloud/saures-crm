"""Offline OBS-01. Exercise the real HTTP parser and collector with an in-memory stream."""
from contextlib import redirect_stderr, redirect_stdout
from http.client import HTTPException, HTTPResponse
from io import BytesIO, StringIO
import json
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

gap = runpy.run_path(str(Path(__file__).with_name("e1-obs-gap.py")))
window = gap["window"]
ping = gap["measure"].__globals__["ping"]
observe = gap["measure"].__globals__["observe"]
PONG = b'{"message":"pong"}'


def reply(body=PONG, extra=0, status=200):
    head = f"HTTP/1.1 {status} Test\r\nContent-Length: {len(body)+extra}\r\n\r\n"
    response = HTTPResponse(SimpleNamespace(makefile=lambda *_: BytesIO(head.encode() + body)))
    response.begin()
    return response


class Window(unittest.TestCase):
    def test_collection_failure_is_recorded_without_a_window(self):
        state = observe.__globals__
        record = {"project": "fixture", "image_id": "test", "token": "private"}
        directory = Path("fixture")
        reports = {}
        with patch.object(state["local"], "save_new", reports.__setitem__), \
             patch.object(state["local"], "read_json", reports.__getitem__), \
             patch.object(state["b01"], "Docker") as docker, \
             patch.object(state["b01"], "verify_inventory", return_value={}):
            for step, failure in (("test_tls", TimeoutError("private")),
                                  ("ping", HTTPException("private")),
                                  ("docker", state["local"].Blocked("private"))):
                docker.side_effect = failure if step == "docker" else None
                tls = failure if step == "test_tls" else lambda _: (None, 0)
                with self.subTest(step=step), patch.dict(state, {
                        "test_tls": Mock(side_effect=tls),
                        "ping": Mock(side_effect=failure)}), \
                     redirect_stdout(StringIO()) as output, self.assertRaises(SystemExit) as exit_code:
                    observe(directory, record, 5)
                self.assertEqual(exit_code.exception.code, 1)
                self.assertNotIn("private", output.getvalue())
                report = json.loads(output.getvalue())
                self.assertEqual(report["failure"], type(failure).__name__)
                self.assertEqual(report["assessment"], {"readiness": "NOT_READY", "alerts": ["PROBE_FAILED"]})
                self.assertFalse(report["complete_window"] or report["operator_notified"])
                self.assertIn(report, reports.values())
        self.assertEqual(len(reports), 3)

    def test_receivers_fail_independently(self):
        state = observe.__globals__
        record = {"project": "fixture", "image_id": "test"}
        with patch.object(state["b01"], "Docker", side_effect=state["local"].Blocked("private")), \
             patch.object(state["local"], "save_new") as save, \
             patch.object(state["local"], "read_json") as read, \
             redirect_stderr(StringIO()) as errors:
            read.side_effect = lambda _: save.call_args.args[1]
            with patch("builtins.print", side_effect=BrokenPipeError), self.assertRaises(SystemExit):
                observe(Path("fixture"), record, 5)
            save.assert_called_once()
            read.assert_called_once()
            self.assertEqual(save.call_args.args[1]["assessment"]["alerts"], ["PROBE_FAILED"])
            closed = StringIO()
            closed.close()
            with redirect_stdout(closed), self.assertRaises(SystemExit) as result:
                observe(Path("fixture"), record, 5)
            self.assertEqual(result.exception.code, 1)
            self.assertEqual(read.call_count, 2)
            save.side_effect = OSError("private")
            with redirect_stdout(StringIO()) as output, self.assertRaises(SystemExit):
                observe(Path("fixture"), record, 5)
            self.assertTrue(json.loads(output.getvalue())["receiver_failed"])
            self.assertNotIn("private", output.getvalue())
            self.assertEqual(errors.getvalue(), "")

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
