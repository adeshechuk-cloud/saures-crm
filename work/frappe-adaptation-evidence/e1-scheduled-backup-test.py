"""No containers or external services. Only synthetic and temporary files."""
import json
from pathlib import Path
import plistlib
import runpy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
spec = runpy.run_path(str(HERE / "e1-b01-idle-backup-test.py"))
module = runpy.run_path(str(HERE / "e1-scheduled-backup.py"))
execute = module["execute"]
env = execute.__globals__
IMAGE, PROJECT = spec["IMAGE"], spec["PROJECT"]


class Schedule(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(env, SITE=self.folder))
        self.enterContext(patch.object(Path, "cwd", return_value=self.folder))

    def test_scheduled_lock_wait(self):
        from contextlib import nullcontext
        from unittest.mock import patch
        fn=spec["host"]["cycle_lock"]
        local=spec["local"]
        busy=local.Blocked("another local operation is active")
        with patch.object(local,"operation_lock",side_effect=[busy,nullcontext()]) as lock, patch("time.sleep") as sleep:
            with fn(True):
                pass
            self.assertEqual(lock.call_count,2)
            sleep.assert_called_once_with(5)
        for scheduled, error in ((False,busy),(True,local.Blocked("owner changed"))):
            with patch.object(local,"operation_lock",side_effect=error),patch("time.sleep") as sleep:
                with self.assertRaises(local.Blocked),fn(scheduled):
                    self.fail()
                sleep.assert_not_called()

    def test_scheduled_no_retry_after_enter(self):
        from contextlib import nullcontext
        fn=spec["host"]["cycle_lock"]
        local=spec["local"]
        with patch.object(local,"operation_lock",return_value=nullcontext()) as lock:
            with self.assertRaises(local.Blocked),fn(True):
                raise local.Blocked("another local operation is active")
            lock.assert_called_once()

    def test_per_user_plist(self):
        fake = self.folder / "venv/bin/python"
        fake.parent.mkdir(parents=True)
        fake.touch()
        with patch.dict(env, ROOT=self.folder):
            job = plistlib.loads(plistlib.dumps(module["plist"](IMAGE, PROJECT)))
        self.assertTrue(job["RunAtLoad"])
        self.assertEqual(job["WorkingDirectory"], str(self.folder))
        self.assertEqual(job["ProgramArguments"][1:3], ["-I","-B"])
        self.assertEqual(job["ProgramArguments"][-4:], ["--image",IMAGE,"--project",PROJECT])
        self.assertLess(job["StartInterval"], 900)
        self.assertNotIn("KeepAlive", job)

    def test_busy(self):
        with module["exclusive"](self.folder), self.assertRaises(BlockingIOError):
            execute(IMAGE, PROJECT, self.folder)

    def test_symlink_lock(self):
        (self.folder / "cycle.lock").symlink_to(self.folder/"other")
        with self.assertRaises(OSError):
            execute(IMAGE, PROJECT, self.folder)
        self.assertFalse((self.folder / "other").exists())

    def test_target(self):
        for image, project in [("latest", PROJECT), (IMAGE, "invalid")]:
            with self.assertRaises(ValueError):
                execute(image, project, self.folder)
        with patch.dict(env, SITE=self.folder/"wrong"), self.assertRaises(ValueError):
            execute(IMAGE, PROJECT, self.folder)

    def test_previous_success_on_failure(self):
        now = spec["NOW"]
        success = dict(snapshot=now, expires=now+900, last_success=now+30)
        with patch.dict(env, run=Mock(side_effect=[success, RuntimeError("sensitive detail"), ValueError()])):
            data = execute(IMAGE, PROJECT, self.folder)
            self.assertTrue(data["ok"])
            self.assertFalse(data["trial"] or data["accepted"])
            error = execute(IMAGE, PROJECT, self.folder)
            self.assertFalse(error["ok"])
            self.assertEqual(error["snapshot"], now)
            self.assertEqual(error["error"], "RuntimeError")
            status = self.folder / "status.json"
            self.assertNotIn("sensitive", status.read_text())
            self.assertEqual(json.loads(status.read_text()), error)
            self.assertFalse(status.stat().st_mode & 0o077)
            other = execute(IMAGE, "saures-frappe-123456789012", self.folder)
            self.assertEqual(other["last_success"], 0)

    def test_capacity_preserves_generations(self):
        archive = self.folder / "backup-0123456789"
        archive.mkdir()
        existing = archive / "x"
        existing.write_bytes(b"original")
        with patch.dict(env, MAX_COUNT=1), self.assertRaises(OSError):
            module["capacity"](self.folder, 1)
        with patch.dict(env, MAX_BYTES=10), self.assertRaises(OSError):
            module["capacity"](self.folder, 1)
        with patch.object(module["shutil"], "disk_usage", return_value=Mock(free=2)), self.assertRaises(OSError):
            module["capacity"](self.folder, 1)
        self.assertEqual(existing.read_bytes(), b"original")

    def fixture(self):
        base = spec["IdleBackup"]("test_verified_trial_after_transient_activity")
        self.addCleanup(base.doCleanups)
        base.setUp()
        return base

    def test_require_receipt(self):
        self.fixture()
        with self.assertRaises(ValueError):
            spec["cycle"](IMAGE, PROJECT, scheduled=True)

    def test_nontrial_never_reuses_trial(self):
        base = self.fixture()
        base.trial = base.source.directory  # mock read-back expects the new destination
        callback = Mock()
        result = spec["cycle"](IMAGE, PROJECT, scheduled=True, on_ready=callback)
        self.assertFalse(result["trial"])
        base.mkdir.assert_not_called()
        self.assertEqual(base.publish.call_args.args[0], base.source.directory)
        base.journal.assert_called_once_with(base.source, base.owner, spec["LOCK"], spec["NOW"], trial=False)
        callback.assert_called_once()

    def _check(self, **changes):
        base = self.fixture()
        base.trial = base.source.directory
        base.journal.return_value.update(image=IMAGE, source=PROJECT, archive=base.publish.return_value)
        pair = dict(current=True, pinned=True, alerts=[], backup_due=spec["NOW"]+900, binlog_due=spec["NOW"]+900)
        pair.update(changes)
        checks = dict(inspect_pair=Mock(return_value=pair), fingerprint=Mock(return_value="d"*64))
        with patch.dict(env, capacity=Mock(), time=Mock(time=lambda:spec["NOW"]+62)), \
             patch.object(module["runpy"], "run_path", side_effect=[spec["host"], checks]):
            return module["run"](IMAGE, PROJECT)

    def test_verified_generation(self):
        data = self._check()
        self.assertEqual(data["expires"], data["snapshot"]+900)
        self.assertEqual(data["pair_sha256"], "d"*64)

    def test_missing_tail(self):
        with self.assertRaises(ValueError):
            self._check(binlog_due=0)

    def test_expired(self):
        with self.assertRaises(ValueError):
            self._check(current=False)


if __name__ == "__main__":
    unittest.main()
