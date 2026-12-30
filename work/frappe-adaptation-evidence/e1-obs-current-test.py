"""OBS-01 offline recovery of the latest complete window. No network, containers or live sites."""
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import json
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
SCRIPT = str(HERE / "pre-stage11-obs.py")
gap = runpy.run_path(str(HERE / "e1-obs-gap.py"))
state = gap["measure"].__globals__
local, b01 = state["local"], state["b01"]
window = state["window_status"]


def saved(name):
    return json.loads((HERE / "e1-444630f" / ("live-" + name + ".json")).read_bytes())


class Current(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.multiple(local, INFRA=root, STATE=root))
        self.enterContext(patch.object(b01, "Docker", side_effect=AssertionError("engine access")))
        self.enterContext(patch.dict(state, test_tls=Mock(side_effect=AssertionError("network access"))))
        self.now = 1798586640
        self.skew = 0
        self.clock = SimpleNamespace(time=lambda: self.now, time_ns=lambda: self.now * 10**9,
                                     monotonic_ns=lambda: (self.now - 1798500000 + self.skew) * 10**9)
        self.enterContext(patch.dict(state, time=self.clock))
        self.image = saved("res")["image"]
        self.directory = root / ("b01-" + self.image[7:19])
        self.directory.mkdir()
        self.owner = dict(kind="b01", stage="ready", token=gap["OWNER"],
                          project=gap["PROJECT"], image_id=self.image)
        self.identity = self.directory / "owner.json"
        local.save_new(self.identity, self.owner)
        self.path = self.directory / "obs-current.json"

    def invoke(self, minutes=None, *, code=0, cli=False):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                if cli:
                    with patch.object(sys, "argv", [SCRIPT, "--image", self.image, "--current"]), \
                            patch("time.time", self.clock.time), patch("time.monotonic_ns", self.clock.monotonic_ns):
                        runpy.run_path(SCRIPT, run_name="__main__")
                else:
                    window(self.directory, self.image, minutes)
            except SystemExit as exc:
                self.assertEqual(exc.code, code)
            else:
                self.assertEqual(0, code)
        self.assertNotIn("private", out.getvalue())
        self.assertNotIn(gap["OWNER"], out.getvalue())
        self.assertEqual(err.getvalue(), "")
        return json.loads(out.getvalue().splitlines()[-1]) if out.getvalue() else None

    def refused(self, reason, **kw):
        result = self.invoke(code=1, **kw)
        self.assertFalse(result["current"] or result["operator_notified"])
        self.assertEqual(result["reason"], reason)
        self.assertEqual(result["assessment"], {"readiness": "NOT_READY", "alerts": ["PROBE_FAILED"]})

    def replay(self, name="return", *, failure=None):
        # Supply only observations, never the saved verdict. Public stats omit the project.
        source, res = saved(name), saved("res")
        self.assertEqual(source["image"], res["image"])
        report, health = source["report"], source["health"]
        first, last = res["attempts"]
        deadlines = (first["measurements"]["before"] if name == "obs" else last["measurements"]["tail"])
        self.now = report["window_epoch"] - 310

        def collect(*_):
            self.now = report["window_epoch"]
            inputs = dict(live=source["ping_status"] == 200, db=state["db_ready"](health["mysql"]),
                          queue=health["queue"] == health["cache"] == "PONG",
                          optional=health["worker_running"] and health["scheduler_running"],
                          outbox_seconds=report["messenger_outbox_age_s"], tls_expires=source["tls"]["expires"],
                          backup_due=deadlines["backup_due"], binlog_due=min(deadlines["backup_due"], deadlines["binlog_due"]))
            return report, dict(inputs=inputs, minutes=source["minutes"], window_epoch=self.now,
                                health_epoch=report["health_epoch"],
                                stats=[gap["PROJECT"] + "-" + row for row in source["stats"]])

        with patch.dict(state, observe=collect):
            if failure:
                self.refused(failure, minutes=5)
            else:
                self.invoke(5)
        return report["assessment"]

    def test_public_windows_and_cli(self):
        for name in ("obs", "return"):
            expected = self.replay(name)
            status = self.invoke(code=int(bool(expected["alerts"])), cli=True)
            self.assertTrue(status["current"])
            self.assertEqual(status["assessment"], expected)
            self.assertFalse(status["operator_notified"])

    def test_collector_publishes_only_after_stats_and_readback(self):
        engine = Mock(directory=self.directory)
        engine.call.return_value = "\n".join(gap["STATS"])
        self.clock.sleep = lambda n: setattr(self, "now", self.now + n)
        start = self.now
        with patch.object(b01, "Docker", return_value=engine), \
                patch.object(b01, "verify_inventory", return_value=gap["IDS"]), \
                patch.dict(state, test_tls=lambda _: (None, start + 30*86400), ping=lambda _: (200, 11),
                           health=lambda *_: (True, "PONG", "PONG", True, True, 0, start+300),
                           archive_deadlines=lambda *_, **kw: (start+400, start+400)):
            self.invoke(5)
            self.assertEqual(self.invoke()["assessment"]["alerts"], [])
            self.now += 40
            self.assertEqual(self.invoke(code=1)["assessment"]["alerts"], ["BACKUP_MISSING", "BINLOG_MISSING"])
            engine.call.return_value = "private"
            self.assertEqual(self.invoke(5, code=1)["assessment"]["readiness"], "NOT_READY")
        self.refused("incomplete")

    def test_tail_expires_with_its_own_base(self):
        self.replay()
        t = self.now
        archive = state["b01_archive"]
        def candidates(*_, backup_only, **kw):
            return ((t+5, t+700), (t+600, 0)) if backup_only else ()
        with patch.object(archive, "_deadlines", candidates), patch.object(archive, "time", self.clock):
            dates = state["archive_deadlines"]
            self.assertEqual(dates(self.directory, self.owner), (t+600, t+700))
            effective = dates(self.directory, self.owner, for_window=True)
            self.assertEqual(effective, (t+600, t+5))
            saved_window = json.loads(self.path.read_bytes())
            saved_window["inputs"].update(backup_due=effective[0], binlog_due=effective[1])
            self.path.write_text(json.dumps(saved_window) + "\n")
            self.now += 4
            self.assertTrue(self.invoke()["current"])
            self.now += 1
            self.assertEqual(dates(self.directory, self.owner), (t+600, 0))
            self.assertEqual(self.invoke(code=1)["assessment"]["alerts"], ["BINLOG_MISSING"])
            saved_window["inputs"]["binlog_due"] = t+700
            self.path.write_text(json.dumps(saved_window) + "\n")
            self.refused("invalid")

    def test_exact_utc_expiry_and_clock_changes(self):
        self.replay()
        self.now += 59
        self.assertTrue(self.invoke()["current"])
        self.now += 1
        self.path.touch()
        self.refused("stale")
        self.now -= 61
        self.refused("invalid")
        self.now += 1
        self.skew = 10
        self.refused("invalid")

    def test_missing_empty_and_partial_are_not_current(self):
        self.refused("missing", cli=True)
        self.replay()
        with patch.object(b01, "Docker", return_value=Mock(directory=self.directory)), \
                patch.object(b01, "verify_inventory", return_value=gap["IDS"]), \
                patch.dict(state, test_tls=lambda _: (None, 0), ping=lambda _: (200, 11)):
            warmup = self.invoke(0)
            self.assertEqual(warmup["ping_status"], 200)
            self.assertNotIn("assessment", warmup)
        self.refused("incomplete")
        for broken in (b'{"private":', b'{"x":1,"x":1}', b"["*1200, b"x"*(state["LIMIT"]+1)):
            self.path.write_bytes(broken)
            self.refused("invalid")

    def test_failed_new_run_and_parallel_collection(self):
        self.replay()

        def interrupt(*_):
            self.refused("busy")
            self.refused("busy", minutes=5)
            raise KeyboardInterrupt

        with patch.dict(state, observe=interrupt):
            self.refused("interrupted", minutes=5)
        self.refused("incomplete")

    def test_owner_and_image_pin(self):
        self.replay()
        for key, value in (("project", "saures-frappe-fffaaa012345"), ("token", "b"*64),
                           ("image_id", self.image[:19] + "0"*52), ("stage", "provisioning")):
            with self.subTest(field=key):
                self.identity.write_text(json.dumps(self.owner | {key: value}))
                self.refused("invalid", cli=True)

    def test_owner_changes_before_publication(self):
        self.replay()
        with patch.dict(state, window_owner=Mock(side_effect=[self.owner, self.owner | dict(token="b"*64)])):
            self.replay(failure="invalid")
        self.refused("incomplete")

    def test_storage_failure_cannot_leave_a_success(self):
        self.replay()
        with patch.object(os, "fsync", side_effect=[None, OSError("private")]):
            self.replay(failure="invalid")
        self.refused("incomplete")

    def test_complete_json_without_readback_is_rejected(self):
        self.replay()
        data = self.path.read_bytes()
        self.assertTrue(data.endswith(b"\n"))
        self.path.write_bytes(data[:-1])
        self.refused("invalid")
        with patch.object(os, "fsync", side_effect=[None, None, OSError("private")]):
            self.replay(failure="invalid")
        self.refused("incomplete")

    def test_damaged_state_never_inherits_ready(self):
        self.replay()
        initial = json.loads(self.path.read_bytes())
        for change in (dict(minutes=initial["minutes"][:-1]), dict(stats=initial["stats"][:-1]),
                       dict(stats=["private"]*8), dict(health_epoch=self.now-121), dict(window_epoch=self.now+1),
                       dict(inputs=initial["inputs"] | {"db": "private"}), dict(assessment={"readiness": "READY"}),
                       dict(project="saures-frappe-fffaaa012345"), dict(image=self.image[:19] + "0"*52)):
            with self.subTest(fields=list(change)):
                self.path.write_text(json.dumps(initial | change) + "\n")
                self.refused("invalid")

    def test_no_redirect_or_blocking_file(self):
        self.replay()
        self.path.rename(self.directory / "preserve")
        self.path.symlink_to(self.directory / "preserve")
        self.refused("invalid")
        self.refused("invalid", minutes=5)
        self.path.unlink()
        os.mkfifo(self.path)
        self.refused("invalid")
        self.assertGreater((self.directory / "preserve").stat().st_size, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
