"""Synthetic five-minute windows. No files, containers, network or real clocks for the probes."""
from contextlib import nullcontext, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "SAURES-CRM-frappe/gates"))
fixtures = runpy.run_path(str(HERE / "e1-b01-continuity-test.py"))
IMAGE, PROJECT, NOW = (fixtures[name] for name in ("IMAGE", "PROJECT", "NOW"))
SCRIPT = str(HERE / "pre-stage11-obs.py")
window = runpy.run_path(SCRIPT)["window_status"]
state = window.__globals__
b01, local = state["b01"], state["local"]


class GenerationWindow(unittest.TestCase):
    def setUp(self):
        src = self.src = fixtures["Continuity"]()
        self.addCleanup(src.doCleanups)
        src.setUp()
        self.stream = io.BytesIO()
        self.stream.fileno = lambda: 1001
        self.reports = {}
        self.mutate = Mock()
        self.engine = Mock(directory=src.root)
        ids = {key: key for key in (*b01.STORAGE, *b01.SERVICES)}
        self.engine.call.return_value = "\n".join(f"{PROJECT}-{key}-1 0.00% 1MiB / 4GiB" for key in ids)
        self.docker = self.enterContext(patch.object(b01, "Docker", return_value=self.engine))
        self.enterContext(patch.object(b01, "verify_inventory", return_value=ids))
        self.enterContext(patch.object(local, "save_new", self.reports.__setitem__))
        self.enterContext(patch.object(local, "read_json", lambda p: src.record.copy()
                                       if p.name == "owner.json" else self.reports[p]))
        self.sync = Mock()
        os = SimpleNamespace(fstat=lambda _: SimpleNamespace(st_mode=0o600), fsync=self.sync)
        fcntl = SimpleNamespace(flock=Mock(), LOCK_EX=1, LOCK_SH=2, LOCK_NB=4)
        clock = SimpleNamespace(time=lambda: src.now, sleep=self.sleep, time_ns=lambda: int(src.now*1e9),
                                monotonic_ns=lambda: int((src.now-NOW+10)*1e9))
        self.enterContext(patch.dict(state, time=clock, local_file=self.file, fcntl=fcntl, os=os,
                                     window_owner=lambda *_: src.record.copy(),
                                     test_tls=lambda _: (None, NOW + 30*86400), ping=lambda _: (200, 15),
                                     health=lambda *_: (True, "PONG", "PONG", True, True, 0, NOW+300)))

    def file(self, path, write=False):
        self.assertEqual(path, self.src.root / "obs-current.json")
        self.stream.seek(0)
        return nullcontext(self.stream)

    def sleep(self, seconds):
        self.src.now += seconds
        if self.src.now == NOW + 120:
            self.mutate()

    def invoke(self, minutes=5, *, pin=True, code=0):
        stream = io.StringIO()
        with redirect_stdout(stream):
            try:
                window(self.src.root, IMAGE, minutes, pin_generation=pin)
            except SystemExit as exc:
                self.assertEqual(exc.code, code)
            else:
                self.assertEqual(code, 0)
        self.assertNotIn(self.src.record["token"], stream.getvalue())
        return json.loads(stream.getvalue().splitlines()[-1])

    def test_new_backup_and_tail_do_not_replace_starting_pair(self):
        old = self.src.add()

        def newer():
            self.src.add(seconds=50, age=20)
            self.src.tree[old]["tails"][NOW] = b"new journal"

        self.mutate.side_effect = newer
        report = self.invoke()
        self.assertEqual(report["generation"]["snapshot"], NOW-200)
        self.assertEqual(report["generation"]["cutoff"], NOW-100)
        self.assertEqual(report["assessment"]["alerts"], [])
        saved = json.loads(self.stream.getvalue())
        self.assertEqual(saved["generation"], report["generation"])
        self.assertEqual((saved["inputs"]["backup_due"], saved["inputs"]["binlog_due"]), (NOW+700, NOW+700))
        self.assertEqual(self.invoke(None)["generation"], report["generation"])
        self.assertEqual(self.invoke(None, pin=False)["generation"], report["generation"])
        self.docker.assert_called_once()

    def test_removed_pair_fails_even_with_a_newer_generation(self):
        old = self.src.add()

        def swap():
            self.src.add(seconds=50, age=10)
            del self.src.tree[old]

        self.mutate.side_effect = swap
        failure = self.invoke(code=1)
        self.assertEqual(failure["assessment"]["readiness"], "NOT_READY")
        self.assertEqual(len(failure["minutes"]), 5)
        self.assertEqual(self.stream.getvalue(), b"")
        self.assertFalse(self.invoke(None, code=1)["current"])

    def test_changed_journal_rejected_by_both_read_modes(self):
        old = self.src.add()
        self.invoke()
        self.src.tree[old]["tails"][NOW-100] = b"replacement"
        for pin in (True, False):
            with self.subTest(pin=pin):
                self.assertFalse(self.invoke(None, pin=pin, code=1)["current"])

    def test_change_during_final_sync_does_not_leave_ready_window(self):
        old = self.src.add()

        def sync(_):
            if self.sync.call_count == 3:
                del self.src.tree[old]

        self.sync.side_effect = sync
        self.assertFalse(self.invoke(code=1)["current"])
        self.assertEqual(self.stream.getvalue(), b"")

    def test_legacy_observation_stays_available_but_is_not_pinned(self):
        self.src.add()
        report = self.invoke(pin=False)
        self.assertNotIn("generation", report)
        self.assertTrue(self.invoke(None, pin=False)["current"])
        self.assertFalse(self.invoke(None, code=1)["current"])

    def test_missing_official_pair_invalidates_previous_window_before_probes(self):
        self.src.add(parent=self.src.root / "idle-trials")
        self.stream.write(b"previous")
        self.assertFalse(self.invoke(code=1)["current"])
        self.docker.assert_not_called()
        self.assertEqual(self.stream.getvalue(), b"")

    def test_insufficient_reserve_before_warmup(self):
        self.src.add(seconds=481)
        self.assertFalse(self.invoke(code=1)["current"])
        self.docker.assert_not_called()

    def test_warmup_consumes_another_minute(self):
        self.src.add(seconds=480)

        def tls(_):
            self.src.now += 60
            return None, NOW + 30*86400

        with patch.dict(state, test_tls=tls):
            failure = self.invoke(code=1)
        self.assertEqual(failure["assessment"]["alerts"], ["PROBE_FAILED"])
        self.assertNotIn("minutes", failure)

    def test_saved_deadline_cannot_be_extended(self):
        self.src.add()
        self.invoke()
        saved = json.loads(self.stream.getvalue())
        saved["inputs"]["backup_due"] += 1
        self.stream = io.BytesIO(json.dumps(saved).encode() + b"\n")
        self.stream.fileno = lambda: 1001
        self.assertFalse(self.invoke(None, code=1)["current"])

    def test_read_expires_at_next_utc_minute_without_reopening_generation(self):
        self.src.add()
        self.invoke()
        self.src.now = NOW + 419
        self.assertTrue(self.invoke(None)["current"])
        self.src.read_tail.reset_mock()
        self.src.now += 1
        self.assertEqual(self.invoke(None, code=1)["reason"], "stale")
        self.src.read_tail.assert_not_called()

    def test_final_read_cannot_outlast_window(self):
        self.src.add()
        self.invoke()
        self.src.now = NOW + 419

        def slow_read(*args):
            self.src.now = NOW + 420
            return self.src.tail(*args)

        self.src.read_tail.side_effect = slow_read
        self.assertEqual(self.invoke(None, code=1)["reason"], "stale")

    def test_unsupported_cli_combinations(self):
        for args in (["--minutes", "0"], ["--freshness"]):
            with self.subTest(args=args), patch.object(sys, "argv", [SCRIPT, "--image", IMAGE, "--pin-generation", *args]), \
                    redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
                runpy.run_path(SCRIPT, run_name="__main__")
            self.assertEqual(exc.exception.code, 2)
        self.docker.assert_not_called()


if __name__ == "__main__":
    unittest.main()
