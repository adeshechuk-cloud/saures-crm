"""Offline OBS-01. Keep observed HTTP metrics across late service and stats failures."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import runpy
from threading import Barrier, get_ident
import unittest
from unittest.mock import Mock, patch

gap = runpy.run_path(str(Path(__file__).with_name("e1-obs-gap.py")))
state = gap["measure"].__globals__
observe = state["observe"]


class Partial(unittest.TestCase):
    def test_malformed_inventory_signals_before_tls(self):
        engine = Mock(directory=Path("fixture"))
        store = {}
        engine.ownership.side_effect = lambda _: {
            "container": [state["local"].Docker.inspect(engine, "container", "fixture")]}
        with patch.object(state["b01"], "Docker", return_value=engine), \
             patch.dict(state, test_tls=Mock(side_effect=AssertionError("unexpected connection"))), \
             patch.object(state["local"], "save_new", store.__setitem__), \
             patch.object(state["local"], "read_json", store.__getitem__):
            for raw in ("[]", "null", "[{}]", '[{"Config":"private"}]'):
                with self.subTest(raw=raw), redirect_stdout(StringIO()) as output:
                    store.clear()
                    engine.call.return_value = raw
                    with self.assertRaises(SystemExit) as err:
                        observe(engine.directory, dict(project=gap["PROJECT"], image_id="fixture"), 5)
                    self.assertEqual(err.exception.code, 1)
                    report, = store.values()
                    self.assertEqual(report, json.loads(output.getvalue()))
                    self.assertNotIn("private", output.getvalue())
                    self.assertNotIn("minutes", report)
                    self.assertEqual(report["assessment"], {"readiness": "NOT_READY", "alerts": ["PROBE_FAILED"]})

    def collect(self, fault, stats=None):
        clock = gap["Clock"]()
        clock.time_ns = lambda: int(clock.now * 1e9)
        store = {}
        engine = Mock(directory=Path("fixture"))
        ids = gap["IDS"]
        elapsed = 0

        def call(command, *args, **kwargs):
            nonlocal elapsed
            if command == "stats":
                if fault == "stats_timeout":
                    elapsed = 120
                    return "\n".join(gap["STATS"])
                if stats is not None:
                    return "\n".join(stats)
                if fault == "receiver":
                    return "\n".join(gap["STATS"])
                raise state["local"].Blocked("private")
            if command == "logs":
                return b"scheduled_job Job OK"
            if command == "container":
                self.assertEqual(args[0], "inspect")
                row = dict(Id=args[1], State=dict(Running=True, Paused=False, Restarting=False))
                if fault == "deadline":
                    elapsed = 90
                if fault == "missing":
                    return "[]"
                if fault == "wrong_type":
                    row["State"]["Running"] = "private"
                if fault == "replaced":
                    row["Id"] = "private"
                if fault == "duplicate_flag":
                    return json.dumps([row]).replace('"Running": true', '"Running": false, "Running": true')
                return json.dumps([row, row] if fault == "duplicate" else [row])
            if args[0] == "db":
                if fault == "health":
                    raise TimeoutError("private")
                if fault == "unexpected":
                    return "11.8.10-MariaDB-private\t1\t1\t0"
                return "11.8.10-MariaDB-ubu2404-log\t1\t1\t0"
            if args[0] == "-i":
                return "private" if fault == "outbox" else "301"
            return "private" if fault in ("outbox", "unexpected") else "PONG"

        def save(path, data):
            if fault == "receiver" and "failed" not in path.name:
                raise OSError("private")
            store[path] = data

        def ping(_):
            if clock.now == 65:
                raise TimeoutError("private")
            if clock.now == 70:
                return None, 10
            return (503 if clock.now % 60 == 15 else 200), 10

        engine.call.side_effect = call
        with patch.dict(state, time=clock, monotonic=lambda: elapsed, ping=ping, test_tls=lambda _: (None, 30*86400)), \
             patch.object(state["b01"], "Docker", return_value=engine), \
             patch.object(state["b01"], "verify_inventory", return_value=ids), \
             patch.object(state["b01_archive"], "deadlines", return_value=(900, 900)), \
             patch.object(state["local"], "save_new", save), \
             patch.object(state["local"], "read_json", store.__getitem__), \
             redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err, \
             self.assertRaises(SystemExit) as stopped:
            observe(engine.directory, dict(project=gap["PROJECT"], image_id="fixture", token=gap["OWNER"]), 5)
        self.assertEqual(stopped.exception.code, 1)
        self.assertTrue(next(iter(store)).name.startswith("obs-failed-"))
        self.assertEqual(err.getvalue(), "")
        self.assertNotIn("private", out.getvalue())
        self.assertNotIn(gap["OWNER"], out.getvalue())
        report, = store.values()
        rows = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(rows[-1], report)
        self.assertEqual(report["assessment"]["readiness"], "NOT_READY")
        self.assertNotIn("docker_stats_snapshot", report)
        self.assertFalse(report["complete_window"] or report["operator_notified"])
        self.assertEqual(report["minutes"], [r for r in rows if "end" in r])
        self.assertEqual([r["requests"] for r in report["minutes"]], [11, 12, 12, 12, 12])
        self.assertEqual([r["errors_5xx"] for r in report["minutes"]], [1]*5)
        self.assertEqual(report["transport_errors"], 1)
        self.assertEqual(report["invalid_replies"], 1)
        self.assertEqual(report["latency_ms"], {"p50": 10, "p95": 10, "p99": 10})
        return report

    def test_missing_second_minute_cannot_publish_ready_after_recovery(self):
        for fault in (None, "health", "archives"):
            with self.subTest(fault=fault):
                report = self.missing_minute(fault)
                if fault is None:
                    self.assertTrue(report["assessment"]["live"])
                    self.assertEqual(report["assessment"]["operation"], "read")
                else:
                    self.assertNotIn("live", report["assessment"])

    def missing_minute(self, fault):
        clock = gap["Clock"]()
        clock.time_ns = lambda: int(clock.now * 1e9)
        engine = Mock(directory=Path("fixture"))
        engine.call.return_value = "\n".join(gap["STATS"])
        store = {}

        def ping(_):
            if 120 <= clock.now < 180:
                raise TimeoutError
            return 200, 10

        with patch.dict(state, time=clock, ping=ping, test_tls=lambda _: (None, 30 * 86400),
                        health=Mock(side_effect=TimeoutError if fault == "health" else None,
                                    return_value=(True, "PONG", "PONG", True, True, 0, 300)),
                        archive_deadlines=Mock(side_effect=ValueError if fault == "archives" else None,
                                               return_value=(900, 900))), \
             patch.object(state["b01"], "Docker", return_value=engine), \
             patch.object(state["b01"], "verify_inventory", return_value=gap["IDS"]), \
             patch.object(state["local"], "save_new", store.__setitem__), \
             patch.object(state["local"], "read_json", store.__getitem__), \
             redirect_stdout(StringIO()), self.assertRaises(SystemExit) as stopped:
            observe(engine.directory, dict(project=gap["PROJECT"], image_id="fixture", token=gap["OWNER"]), 5)
        self.assertEqual(stopped.exception.code, 1)
        (path, report), = store.items()
        self.assertTrue(path.name.startswith("obs-failed-"))
        self.assertFalse(report["complete_window"])
        self.assertEqual(report["assessment"]["readiness"], "NOT_READY")
        self.assertCountEqual(report["assessment"]["alerts"], ["PROBE_FAILED", "NO_TRAFFIC"])
        self.assertEqual([m["requests"] for m in report["minutes"]], [12, 0, 12, 12, 12])
        self.assertEqual(report["transport_errors"], 12)
        return report

    def test_health_failure(self):
        report = self.collect("health")
        self.assertEqual(report["failure"], "TimeoutError")
        self.assertNotIn("health_epoch", report)
        self.assertEqual(report["assessment"]["alerts"], ["PROBE_FAILED"])

    def test_parallel_health_preserves_order_and_budget(self):
        # The log, DB and outbox readers must all enter before any can return.
        clock = [0]
        first = Barrier(3, action=lambda: clock.__setitem__(0, 30), timeout=5)
        calls = {}
        order = []
        engine = Mock()

        def call(command, *args, timeout, **kwargs):
            name = args[-1] if command == "container" else ("logs" if command == "logs" else args[0])
            calls[name] = (get_ident(), timeout)
            if name in ("logs", "-i", "db"):
                first.wait()
            if name == "logs":
                order.append(name)
                return b"scheduled_job Job OK"
            if command == "container":
                order.append(name)
                return json.dumps([dict(Id=name, State=dict(Running=name != "worker", Paused=False, Restarting=False))])
            if name == "db":
                return "11.8.10-MariaDB-ubu2404-log\t1\t1\t0"
            return "301" if name == "-i" else "PONG"

        engine.call.side_effect = call
        with patch.dict(state, monotonic=lambda: clock[0]), redirect_stdout(StringIO()) as output:
            result = state["health"](engine, gap["IDS"], 90)
        self.assertEqual(result[:-1], (True, "PONG", "PONG", False, 1, 301))
        self.assertFalse(json.loads(output.getvalue())["worker_running"])
        self.assertEqual(order, ["logs", "worker", "scheduler"])
        self.assertEqual(len({tid for tid, _ in calls.values()}), 3)
        self.assertEqual({name: limit for name, (_, limit) in calls.items()},
                         {"-i": 45, "db": 90, "logs": 90, "redis-queue": 60, "redis-cache": 60,
                          "worker": 60, "scheduler": 60})

    def test_deadlines_keep_all_five_minutes(self):
        for fault in ("deadline", "stats_timeout"):
            with self.subTest(fault=fault):
                report = self.collect(fault)
                self.assertEqual(report["failure"], "TimeoutError")
                self.assertEqual("health_epoch" in report, fault == "stats_timeout")
                self.assertIn("PROBE_FAILED", report["assessment"]["alerts"])

    def test_sample_line_is_indivisible(self):
        stream = Mock()
        with redirect_stdout(stream):
            state["emit_sample"]({"end": 360})
        stream.write.assert_called_once_with('{"end": 360}\n')
        stream.flush.assert_called_once()

    def test_outbox_failure(self):
        self.assertEqual(self.collect("outbox")["failure"], "ValueError")

    def test_invalid_service_state(self):
        for fault in ("missing", "wrong_type", "duplicate", "replaced", "duplicate_flag"):
            with self.subTest(fault=fault):
                report = self.collect(fault)
                self.assertEqual(report["failure"], "ValueError")
                self.assertNotIn("health_epoch", report)

    def test_stats_failure_preserves_evaluated_alerts(self):
        report = self.collect("stats")
        self.assertEqual(report["failure"], "Blocked")
        self.assertEqual(report["messenger_outbox_age_s"], 301)
        self.assertCountEqual(report["assessment"]["alerts"], ["PROBE_FAILED", "OUTBOX_LAG", "HTTP_5XX"])

    def test_rejects_untrusted_stats_with_exit_zero(self):
        rows = gap["STATS"]
        cases = [[], rows[:-1], rows + [rows[0]], rows[:-1] + [rows[0]]]
        for old, new in ((gap["PROJECT"], "saures-frappe-ffffffffffff"), ("-db-1", "-db-2"),
                         ("-db-1", "-private-1"), ("0.00%", "NaN%"), ("0.00%", "1.23"),
                         ("MiB", "private"), ("GiB", ""), ("32.91", "-1"), ("GiB", "GiB private")):
            cases.append([rows[0].replace(old, new), *rows[1:]])
        for index, stats in enumerate(cases):
            with self.subTest(case=index):
                report = self.collect("bad_stats", stats)
                self.assertEqual(report["failure"], "ValueError")
                self.assertCountEqual(report["assessment"]["alerts"], ["PROBE_FAILED", "OUTBOX_LAG", "HTTP_5XX"])

    def test_unexpected_service_replies_are_redacted(self):
        report = self.collect("unexpected")
        self.assertCountEqual(report["assessment"]["alerts"],
                              ["PROBE_FAILED", "DATABASE", "QUEUE", "OUTBOX_LAG", "HTTP_5XX"])

    def test_receiver_failure_keeps_only_aggregates(self):
        report = self.collect("receiver")
        self.assertEqual(report["failure"], "OSError")
        self.assertCountEqual(report["assessment"]["alerts"], ["PROBE_FAILED", "OUTBOX_LAG", "HTTP_5XX"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
