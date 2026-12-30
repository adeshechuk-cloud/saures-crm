"""OBS-01 diagnostics. Virtual clock, in-memory receiver and synthetic services only."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import runpy
from threading import Event
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
partial = runpy.run_path(str(HERE / "e1-obs-partial-test.py"))
gap, state = partial["gap"], partial["state"]


class Diagnostics(unittest.TestCase):
    def test_owner_and_window_must_still_match_after_final_sync(self):
        current = runpy.run_path(str(HERE / "e1-obs-current-test.py"))["Current"]
        for call, reason in ((2, "invalid"), (3, "invalid"), (3, "stale")):
            with self.subTest(sync=call, reason=reason):
                case = current()
                case.setUp()
                sync = os.fsync
                count = 0

                def delayed(fd):
                    nonlocal count
                    sync(fd)
                    count += 1
                    if count == call:
                        if reason == "stale":
                            case.now += 60
                        else:
                            case.identity.write_text(json.dumps(case.owner | dict(token="b"*64)))

                try:
                    with patch.object(os, "fsync", delayed):
                        case.replay("return", failure=reason)
                    self.assertEqual(case.path.read_bytes(), b"")
                    case.refused("incomplete")
                finally:
                    case.doCleanups()

    def test_early_failure_has_no_invented_samples(self):
        saved = {}
        with patch.object(state["b01"], "Docker", return_value=Mock()), \
             patch.object(state["b01"], "verify_inventory", return_value={}), \
             patch.object(state["local"], "save_new", saved.__setitem__), \
             patch.object(state["local"], "read_json", saved.__getitem__), \
             patch.dict(state, monotonic=lambda: 0, test_tls=Mock(side_effect=TimeoutError("private"))), \
             redirect_stdout(StringIO()) as output, self.assertRaises(SystemExit) as stop:
            state["observe"](HERE, dict(project=gap["PROJECT"], image_id="fixture"), 5)
        self.assertEqual(stop.exception.code, 1)
        report, = saved.values()
        self.assertEqual(report, json.loads(output.getvalue()))
        self.assertNotIn("private", output.getvalue())
        self.assertNotIn("minutes", report)
        self.assertEqual(report["diagnostic"], dict(stage="tls", timing="early", elapsed_ms=0))

    def test_failed_service_or_parse_before_deadline(self):
        for fault, name in (("health", "db"), ("outbox", "outbox"), ("wrong_type", "worker")):
            with self.subTest(fault=fault):
                info = partial["Partial"]().collect(fault)["diagnostic"]
                self.assertEqual((info["stage"], info["timing"]), ("health", "late"))
                self.assertFalse(info["deadline_reached"])
                self.assertEqual(info["probes"][name], dict(status="failed", start_ms=0, elapsed_ms=0))

    def test_separate_health_and_stats_deadlines(self):
        collect = partial["Partial"]().collect
        info = collect("deadline")["diagnostic"]
        self.assertTrue(info["deadline_reached"])
        self.assertEqual(info["probes"]["worker"], dict(status="late", start_ms=0, elapsed_ms=90000))
        self.assertEqual(info["probes"]["scheduler"]["status"], "no_budget")
        for fault, stage in (("stats_timeout", "stats"), ("bad_stats", "stats"), ("receiver", "receiver")):
            with self.subTest(fault=fault):
                info = collect(fault, [])["diagnostic"] if fault == "bad_stats" else collect(fault)["diagnostic"]
                self.assertEqual((info["stage"], info["timing"]), (stage, "late"))
                self.assertNotIn("probes", info)

    def test_timeout_snapshots_inflight_reads_without_waiting_or_leaking(self):
        # Same boundary as attempt five. Force Future.result(timeout=0) while
        # two readers are blocked. Release them only after the failure is saved.
        clock = gap["Clock"]()
        clock.time_ns = lambda: int(clock.now * 1e9)
        elapsed = 0
        ready = {name: Event() for name in ("db", "logs", "redis-cache")}
        release = Event()
        ids = {name: "private-id-" + name for name in gap["IDS"]}
        saved = {}
        engine = Mock(directory=HERE)

        def call(command, *args, **kw):
            if command == "logs" or args[0] == ids["db"]:
                ready["logs" if command == "logs" else "db"].set()
                if not release.wait(5):
                    raise AssertionError("Collector waited past deadline")
                raise state["local"].Blocked("private-command private-stderr")
            if args[0] == ids["redis-cache"]:
                ready["redis-cache"].set()
            return "private-response" if args[0] == "-i" else "PONG"

        def ping(_):
            nonlocal elapsed
            if clock.now == 355:
                for event in ready.values():
                    self.assertTrue(event.wait(5))
                elapsed = 90
            return 200, 10

        engine.call.side_effect = call
        outer = ThreadPoolExecutor(max_workers=1)

        def pool(max_workers):
            return outer if max_workers == 1 else ThreadPoolExecutor(max_workers=max_workers)

        with patch.dict(state, time=clock, monotonic=lambda: elapsed, ping=ping, ThreadPoolExecutor=pool,
                        test_tls=lambda _: (None, 30 * 86400)), \
             patch.object(state["b01"], "Docker", return_value=engine), \
             patch.object(state["b01"], "verify_inventory", return_value=ids), \
             patch.object(state["local"], "save_new", saved.__setitem__), \
             patch.object(state["local"], "read_json", saved.__getitem__), \
             redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()) as errors:
            try:
                with self.assertRaises(SystemExit) as stop:
                    state["observe"](HERE, dict(project=gap["PROJECT"], image_id="fixture", token=gap["OWNER"]), 5)
                self.assertEqual(stop.exception.code, 1)
                report, = saved.values()
                frozen = json.dumps(report)
            finally:
                release.set()
                outer.shutdown(wait=True)
        self.assertEqual(frozen, json.dumps(report))
        self.assertEqual(errors.getvalue(), "")
        self.assertNotIn("private", output.getvalue())
        self.assertNotIn(gap["OWNER"], output.getvalue())
        self.assertEqual(json.loads(output.getvalue().splitlines()[-1]), report)
        self.assertEqual(report["assessment"], dict(readiness="NOT_READY", alerts=["PROBE_FAILED"]))
        self.assertEqual(len(report["minutes"]), 5)
        self.assertFalse(report["complete_window"] or report["operator_notified"])
        info = report["diagnostic"]
        self.assertEqual((info["stage"], info["timing"], info["elapsed_ms"]), ("health", "late", 90000))
        self.assertTrue(info["deadline_reached"])
        self.assertLess(len(json.dumps(info)), 1024)
        probes = info["probes"]
        self.assertEqual(set(probes), {"db", "outbox", "redis-cache", "redis-queue", "worker_logs", "worker", "scheduler"})
        for name in ("db", "worker_logs"):
            self.assertEqual(probes[name], dict(status="running", start_ms=0, elapsed_ms=90000))
        for name in ("worker", "scheduler"):
            self.assertEqual(probes[name], dict(status="not_started"))
        self.assertEqual(probes["outbox"]["status"], "failed")
        self.assertEqual(probes["redis-queue"]["status"], "done")

    def test_bounded_timings(self):
        with patch.dict(state, monotonic=Mock(side_effect=[10, 11, 12, 99999, 99999])):
            progress = state["ProbeProgress"]()
            progress.enter("health")
            progress.deadline = 101
            progress.run("db", lambda: "private")
            info = progress.failure({"minutes": []})
        self.assertEqual(info["elapsed_ms"], 120000)
        self.assertEqual(info["probes"]["db"], dict(status="late", start_ms=1000, elapsed_ms=120000))


if __name__ == "__main__":
    unittest.main(verbosity=2)
