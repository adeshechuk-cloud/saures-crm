"""Offline alert tests. No launcher, site, service or macOS notification is used."""
import hashlib
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import subprocess
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("alerts", Path(__file__).with_name("e1-alert.py"))
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)


class Alerts(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.enterContext(patch.object(app, "RESULTS", self.root))
        self.disk = self.enterContext(patch.object(app.shutil,"disk_usage"))
        self.disk.return_value.free = 10 * 1024**3
        self.run_mock = self.enterContext(patch.object(app.subprocess, "run"))
        self.args = SimpleNamespace(project="saures-frappe-" + "a"*12, image="sha256:" + "b"*64,
                                    launcher=self.root / "shortcut")
        self.raw = (f"app = '{self.args.image}'\nproject = '{self.args.project}'\n"
                    "host, port = '127.0.0.1', 18811\n").encode()
        self.args.launcher.write_bytes(self.raw)
        self.args.launcher.chmod(0o700)
        self.args.launcher_sha256 = hashlib.sha256(self.raw).hexdigest()
        self.status = self.root/"scheduled/status.json"
        self.status.parent.mkdir()
        self.record = dict(project=self.args.project, image=self.args.image, ok=True, error=None,
                           trial=False, snapshot=1000, last_success=1050, expires=1900)

    def fresh(self, now=1100, **changes):
        self.status.write_text(json.dumps(dict(self.record, **changes)))
        self.status.chmod(0o600)
        return app.fresh(self.status, self.args.project, self.args.image, now)

    def test_regular_only(self):
        self.assertTrue(self.fresh())
        for change in (dict(trial=True), dict(ok=False), dict(error="busy"),
                       dict(project="other"), dict(image="other"), dict(snapshot=True),
                       dict(last_success=1101), dict(last_success=999), dict(expires=1901),dict(now=1900)):
            with self.subTest(change=change):
                self.assertFalse(self.fresh(**change))

    def test_missing_corrupt_and_insecure(self):
        def read():
            return app.fresh(self.status, self.args.project, self.args.image, 1100)
        self.assertFalse(read())
        self.status.write_text("{")
        self.status.chmod(0o600)
        self.assertFalse(read())
        self.assertTrue(self.fresh())
        self.status.chmod(0o644)
        self.assertFalse(read())
        self.status.unlink()
        self.status.symlink_to(self.args.launcher)
        self.assertFalse(read())

    def test_launcher_verified_and_check_only(self):
        self.run_mock.return_value.returncode = 0
        self.assertTrue(app.site(self.args))
        self.assertEqual(self.run_mock.call_args.args[0], ["/bin/sh", "-s", "--", "--check"])
        self.assertEqual(self.run_mock.call_args.kwargs["input"], self.raw)
        self.run_mock.reset_mock()
        self.args.launcher.write_bytes(self.raw + b"x")
        self.assertFalse(app.site(self.args))
        self.args.launcher.write_bytes(self.raw)
        self.args.project = "other"
        self.assertFalse(app.site(self.args))
        self.run_mock.assert_not_called()

    def test_busy_retry_and_timeout(self):
        self.run_mock.side_effect = [SimpleNamespace(returncode=1,stderr=b"another local operation is active"),
                                     SimpleNamespace(returncode=0), subprocess.TimeoutExpired("check",60)]
        with patch.object(app.time,"sleep") as wait:
            self.assertTrue(app.site(self.args))
            wait.assert_called_once_with(8)
            self.assertFalse(app.site(self.args))

    def test_disk_threshold(self):
        with patch.object(app, "certificate",return_value=True), patch.object(app, "site",return_value=True), patch.object(app, "fresh",return_value=True):
            for free, expected in ((8*1024**3, []),(8*1024**3-1, ["DISK"]),(0, ["DISK"])):
                self.disk.return_value.free = free
                self.assertEqual(app.check(self.args)["failures"],expected)
            self.disk.side_effect=OSError()
            self.assertEqual(app.check(self.args)["failures"],["DISK"])
            self.assertEqual(app.transition(["DISK"],[]),app.MESSAGES["DISK"][1])

    def test_tls_threshold(self):
        with patch.object(app,"private_file", return_value=b"fixture"):
            self.run_mock.return_value.returncode = 1
            self.assertFalse(app.certificate(self.args.image))
            self.assertEqual(self.run_mock.call_args.args[0][-2:], ["-checkend", "1209600"])
            self.run_mock.return_value.returncode = 0
            self.assertTrue(app.certificate(self.args.image))

    def test_check_without_side_effects(self):
        self.disk.side_effect = OSError()
        self.run_mock.return_value.returncode = 1
        self.run_mock.return_value.stderr = b"do not expose"
        report = app.check(self.args)
        self.assertEqual(set(report["failures"]), set(app.MESSAGES))
        self.assertNotIn("do not expose", str(report))
        self.assertFalse((self.root/"alerts").exists())
        self.assertEqual(self.run_mock.call_count, 1)

    def test_notifications_on_transitions_only(self):
        states = [[], ["SITE"], ["SITE"], ["SITE","BACKUP"], ["BACKUP"], [], []]
        with patch.object(app, "check", side_effect=[dict(project=self.args.project, image=self.args.image,
                         failures=row) for row in states]), patch.object(app, "notify", return_value=True) as notify:
            for row in states:
                report = app.update(self.args)
                self.assertEqual(report["announced"], row)
            self.assertEqual([call.args[0] for call in notify.call_args_list],
                             [app.MESSAGES[k][i] for i in (0,1) for k in ("SITE","BACKUP")])
            self.assertEqual((self.root/"alerts/status.json").stat().st_mode & 0o777,0o600)

    def test_failed_delivery_retries(self):
        report = dict(project=self.args.project, image=self.args.image, failures=["TLS"])
        with patch.object(app, "check", side_effect=lambda args: dict(report)), \
                patch.object(app, "notify", side_effect=[False,True]) as notify:
            for expected in ("retry","submitted","unchanged"):
                self.assertEqual(app.update(self.args)["notification"],expected)
            self.assertEqual(notify.call_count, 2)

    def test_notify_static_script(self):
        self.run_mock.return_value.returncode = 0
        self.assertTrue(app.notify("fixture"))
        args = self.run_mock.call_args.args[0]
        self.assertEqual(args[0], "/usr/bin/osascript")
        self.assertEqual(args[-1], "fixture")
        self.assertNotIn("fixture", args[2])


if __name__ == "__main__":
    unittest.main()
