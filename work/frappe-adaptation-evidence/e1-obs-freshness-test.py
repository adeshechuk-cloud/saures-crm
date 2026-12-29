"""Offline OBS-01. CLI, temporary synthetic archives and private QA socketpairs only."""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import gzip
from io import StringIO
import json
from pathlib import Path
import runpy
import socket
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1] / "SAURES-CRM-frappe"
sys.path[:0] = [str(HERE), str(ROOT / "infra"), str(ROOT / "gates")]
import b01
import b01_archive
import local
from test_b01_archive import REPLAY, fixture, publish_tail

IMAGE = "sha256:" + "c" * 64
OWNER = "a" * 64
FOREIGN = "b" * 64
SCRIPT = str(HERE / "pre-stage11-obs.py")


class Freshness(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory())).resolve()
        self.folder = root / ("b01-" + IMAGE[7:19])
        self.folder.mkdir()
        stack.enter_context(patch.object(local, "STATE", root))
        stack.enter_context(patch.object(local, "INFRA", root))
        stack.enter_context(patch.object(Path, "home", return_value=root))
        stack.enter_context(patch.object(b01, "Docker", side_effect=AssertionError("Unexpected Docker")))
        stack.enter_context(patch.object(sys, "path", sys.path.copy()))
        self.record = dict(kind="b01", image_id=IMAGE, stage="ready",
                           project="saures-frappe-0123456789ab", token=OWNER)
        local.save_new(self.folder / "owner.json", self.record)

    def collect(self, alerts, *, failed=False):
        previous = set(self.folder.glob("obs-freshness-*.json"))
        with patch.object(sys, "argv", [SCRIPT, "--image", IMAGE, "--freshness"]), \
             redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()) as errors:
            if alerts or failed:
                with self.assertRaises(SystemExit) as result:
                    runpy.run_path(SCRIPT, run_name="__main__")
                self.assertEqual(result.exception.code, 1)
            else:
                runpy.run_path(SCRIPT, run_name="__main__")
        self.assertEqual(errors.getvalue(), "")
        self.assertNotIn("private error", output.getvalue())
        self.assertNotIn(OWNER, output.getvalue())
        self.assertNotIn(FOREIGN, output.getvalue())
        self.assertNotIn("READY", output.getvalue())
        report = json.loads(output.getvalue())
        self.assertEqual(report["alerts"], alerts)
        self.assertFalse(report["operator_notified"])
        self.assertNotIn("minutes", report)
        if not report.get("receiver_failed"):
            saved, = set(self.folder.glob("obs-freshness-*.json")) - previous
            self.assertEqual(local.read_json(saved), report)
        if not report.get("qa_failed"):
            self.assertEqual(report["qa"]["received"], {"freshness": alerts})
            self.assertEqual(report["qa"]["acknowledged"], 1)
            self.assertEqual(report["qa"]["alert_frames"], int(bool(alerts)))
        return report

    def test_real_capture_and_loss(self):
        missing = ["BACKUP_MISSING", "BINLOG_MISSING"]
        self.assertIsNone(self.collect(missing)["backup_remaining_s"])
        archive = self.folder / "restore-0123456789"
        archive.mkdir()
        now = int(time.time())
        parts = fixture() | dict(binlog=gzip.compress(REPLAY))
        b01_archive.write_parts(archive, dict(app_id=IMAGE, app_tag=IMAGE), parts, now - 30, now)
        good = self.collect([])
        self.assertEqual((good["backup_due"], good["binlog_due"]), (now + 870, now + 900))
        self.assertEqual(good["backup_remaining_s"], now + 870 - good["now"])
        with patch.object(time, "time", return_value=now + 901):
            self.collect(missing)
        (archive / "binlog.sfrappe").write_bytes(b"broken")
        self.collect(missing)

    def test_full_backup_cannot_silence_binlog(self):
        now = int(time.time())
        parts = fixture()
        b01_archive.publish_backup(self.folder, dict(app_id=IMAGE, app_tag=IMAGE), parts, now)
        report = self.collect(["BINLOG_MISSING"])
        self.assertEqual(report["backup_due"], now + 900)
        self.assertIsNone(report["binlog_remaining_s"])

    def test_manual_binlog_never_refreshes_snapshot(self):
        window = runpy.run_path(str(HERE / "e1-obs-gap.py"))["window"]
        lock = dict(app_id=IMAGE, app_tag=IMAGE)
        cutoff = int(time.time())
        snapshot = cutoff - 30
        archive = self.folder / b01_archive.publish_backup(self.folder, lock, fixture(), snapshot)
        publish_tail(archive, snapshot, cutoff, lock)
        good = self.collect([])
        self.assertEqual((good["backup_due"], good["binlog_due"]), (snapshot + 900, cutoff + 900))
        report, _ = window({}, directory=self.folder, record=self.record, archive=b01_archive)
        self.assertEqual(report["assessment"]["alerts"], [])
        # A newer independent snapshot must not drop a still valid binlog.
        b01_archive.publish_backup(self.folder, lock, fixture(), cutoff)
        newer = self.collect([])
        self.assertEqual((newer["backup_due"], newer["binlog_due"]), (cutoff + 900, cutoff + 900))
        # The binlog is only valid until its own base snapshot expires.
        with patch.object(time, "time", return_value=snapshot + 900):
            self.collect(["BINLOG_MISSING"])
        with patch.object(time, "time", return_value=cutoff + 900):
            self.collect(["BACKUP_MISSING", "BINLOG_MISSING"])
        (archive / f"binlog-{cutoff}.sfrappe").write_bytes(b"broken")
        broken = self.collect(["BINLOG_MISSING"])
        self.assertEqual((broken["backup_due"], broken["binlog_due"]), (cutoff + 900, 0))
        report, _ = window({}, directory=self.folder, record=self.record, archive=b01_archive)
        self.assertEqual(report["assessment"]["alerts"], ["BINLOG_MISSING"])

    def test_other_project_same_image_in_both_modes(self):
        window = runpy.run_path(str(HERE / "e1-obs-gap.py"))["window"]
        now = int(time.time())
        archive = self.folder / "restore-0123456789"
        archive.mkdir()
        lock = dict(app_id=IMAGE, app_tag=IMAGE)
        parts = fixture()
        b01_archive.write_parts(archive, lock, parts | dict(binlog=gzip.compress(REPLAY)), now - 30, now)
        b01_archive.publish_backup(self.folder, lock, parts, now)
        self.collect([])
        other = self.record | dict(project="saures-frappe-9876543210ab", token=FOREIGN)
        (self.folder / "owner.json").write_text(json.dumps(other))
        missing = ["BACKUP_MISSING", "BINLOG_MISSING"]
        report = self.collect(missing)
        self.assertEqual((report["backup_due"], report["binlog_due"]), (0, 0))
        sample = runpy.run_path(str(HERE / "e1-obs-receipt.py"), init_globals={"image": IMAGE})["sample"]
        receipt = sample()
        self.assertEqual((receipt["backup_due"], receipt["binlog_due"]), (0, 0))
        report, rows = window({}, directory=self.folder, record=other, archive=b01_archive)
        self.assertEqual(len(rows), 5)
        self.assertEqual(report["assessment"]["alerts"], missing)
        self.assertNotIn(FOREIGN, json.dumps(report))
        # A project replacement during the five-minute window must also fail.
        with self.assertRaises(ValueError):
            window({}, directory=self.folder, record=self.record, archive=b01_archive)

    def test_owner_changed_after_startup(self):
        path = self.folder / "owner.json"
        for changed in (None, [], self.record | dict(token=FOREIGN)):
            path.write_text(json.dumps(changed))
            read = local.read_json
            initial = [self.record]
            def read_owner(p):
                return initial.pop() if p == path and initial else read(p)
            with self.subTest(value=type(changed).__name__), patch.object(local, "read_json", read_owner):
                self.assertEqual(self.collect(["PROBE_FAILED"])["failure"], "ValueError")

    def test_missing_owner_fails_before_archive_read(self):
        path = self.folder / "owner.json"
        with patch.object(b01_archive, "deadlines") as read:
            for invalid in (None, "", "short", 1):
                with self.subTest(token=invalid):
                    path.write_text(json.dumps(self.record | dict(token=invalid)))
                    self.collect(["PROBE_FAILED"])
            read.assert_not_called()

    def test_mode_cannot_impersonate_http_window(self):
        with patch.object(sys, "argv", [SCRIPT, "--image", IMAGE, "--minutes", "5", "--freshness"]), \
             redirect_stderr(StringIO()), self.assertRaises(SystemExit) as result:
            runpy.run_path(SCRIPT, run_name="__main__")
        self.assertEqual(result.exception.code, 2)
        self.assertFalse(list(self.folder.glob("obs-*.json")))

    def test_independent_deadlines(self):
        with patch.object(time, "time", return_value=10000):
            for dates, alerts in (((10001, 0), ["BINLOG_MISSING"]), ((10000, 10001), ["BACKUP_MISSING"]),
                                  ((10001, 10001), []), ((True, 10002), ["PROBE_FAILED"]),
                                  ((10901, 10002), ["PROBE_FAILED"])):
                with self.subTest(dates=dates), patch.object(b01_archive, "deadlines", return_value=dates):
                    self.collect(alerts)

    def test_read_error_is_sanitized(self):
        with patch.object(b01_archive, "deadlines", side_effect=OSError("private error")):
            self.assertEqual(self.collect(["PROBE_FAILED"])["failure"], "OSError")

    def test_bad_qa_receipt(self):
        send = socket.socket.sendall
        def corrupted(sock, data):
            return send(sock, b"x"*32 if len(data) == 32 else data)
        with patch.object(socket.socket, "sendall", corrupted), \
             patch.object(b01_archive, "deadlines", return_value=(int(time.time())+60,)*2):
            self.assertTrue(self.collect([], failed=True)["qa_failed"])

    def test_local_record_failure(self):
        with patch.object(local, "save_new", side_effect=OSError("private error")), \
             patch.object(b01_archive, "deadlines", return_value=(int(time.time())+60,)*2):
            self.assertTrue(self.collect([], failed=True)["receiver_failed"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
