"""Offline recovery fence tests. No daemon, files from B01 or network."""
from contextlib import nullcontext, redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import runpy
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "SAURES-CRM-frappe/infra")]
import b01
import local

recovery = runpy.run_path(str(HERE / "pre-stage11-recovery.py"))
guard = recovery["require_stopped"]
SERVICE = "com.docker.compose.service"
RESTARTED = "2026-12-29T10:01:00Z"


def stopped(service, ident):
    return {"Config": {"Labels": {SERVICE: service}}, "Id": ident,
            "HostConfig": {"RestartPolicy": {"Name": "no"}},
            "State": {"Status": "exited", "Running": False, "Restarting": False, "ExitCode": 0,
                      "StartedAt": "2026-12-29T10:00:00Z"}}


class Fence(unittest.TestCase):
    def setUp(self):
        names = [*b01.STORAGE, *b01.SERVICES]
        self.ids = {name: f"{i:064x}" for i, name in enumerate(names, 1)}
        self.rows = [stopped(k, v) for k, v in self.ids.items()]
        self.engine = Mock(spec=local.Docker)
        self.record = {"project": "fixture"}

    def check(self, rows, ids=None):
        self.engine.ownership.return_value = {"container": rows}
        guard(self.engine, self.record, self.ids if ids is None else ids)

    def test_source_and_recovery_copy(self):
        self.check(self.rows[::-1])
        target = {k: v for k, v in self.ids.items() if k not in ("worker", "scheduler")}
        self.check([stopped(k, v) for k, v in target.items()], target)

    def test_removed_changed_or_duplicate(self):
        replaced = deepcopy(self.rows)
        replaced[0]["Id"] = "a" * 64
        swapped = deepcopy(self.rows)
        swapped[0]["Id"], swapped[1]["Id"] = swapped[1]["Id"], swapped[0]["Id"]
        for rows in ([], self.rows[1:], replaced, swapped, self.rows + [self.rows[0]],
                     self.rows + [stopped("ops", "b" * 64)]):
            with self.subTest(count=len(rows)), self.assertRaises(ValueError):
                self.check(rows)
        with self.assertRaises(ValueError):
            self.check([], {})

    def test_uncertain_shutdown(self):
        for state in ({"Status": "created"}, {"Running": True}, {"Running": None},
                      {"Restarting": True}, {"ExitCode": 137}, {"StartedAt": None},
                      {"StartedAt": "0001-01-01T00:00:00Z"}):
            rows = deepcopy(self.rows)
            rows[0]["State"].update(state)
            with self.subTest(state=state), self.assertRaises(ValueError):
                self.check(rows)
        rows = deepcopy(self.rows)
        rows[-1]["HostConfig"]["RestartPolicy"]["Name"] = "always"
        with self.assertRaises(ValueError):
            self.check(rows)

    def test_fresh_inspection_after_first_success(self):
        self.check(self.rows)
        # Reproduce the gap in the previous local.stopped-only check.
        self.engine.ownership.return_value = {"container": []}
        local.stopped(self.engine, self.record)
        with self.assertRaisesRegex(ValueError, "inventory changed"):
            guard(self.engine, self.record, self.ids)
        self.engine.ownership.side_effect = local.Blocked("foreign resource")
        with self.assertRaises(local.Blocked):
            guard(self.engine, self.record, self.ids)
        self.engine.call.assert_not_called()

    def test_return_to_source(self):
        for fault, error in (("normal", None), ("sql", "SQL failed"), ("lost_db", "inventory changed"),
                             ("bootstrap", "Unconfirmed"), ("partial_up", "Unconfirmed"),
                             ("replaced_redis", "Unconfirmed"), ("source_changed", "inventory changed")):
            with self.subTest(fault=fault), TemporaryDirectory() as folder:
                self.exercise_drill(Path(folder), fault, error)

    def test_failed_save_cannot_reuse_an_old_dump(self):
        for fault in ("save_error_reply", "save_empty_reply"):
            with self.subTest(fault=fault), TemporaryDirectory() as folder:
                self.exercise_drill(Path(folder), fault, "Redis snapshot not confirmed")

    def test_return_across_restart_or_replacement(self):
        for fault, error in (("source_restarted", "restarted"), ("target_restarted", "restarted"),
                             ("early_source_restarted", "restarted"),
                             ("source_during_restore", "restarted"), ("target_live", "not safely stopped"),
                             ("target_during_probe", "not safely stopped"),
                             ("target_replaced", "inventory changed"), ("target_during_start", "restarted"),
                             ("worker_replaced", "inventory changed"), ("start_error", "partial restart")):
            with self.subTest(fault=fault), TemporaryDirectory() as folder:
                self.exercise_drill(Path(folder), fault, error)

    def test_queue_poll_with_stopped_or_returning_copy(self):
        for fault, error in (("probe_error", "HGET failed"), ("probe_interrupt", "interrupted"),
                             ("probe_timeout", "Pending probe did not finish"), ("probe_retry", None)):
            for returning in (False, True):
                with self.subTest(fault=fault, returning=returning), TemporaryDirectory() as folder:
                    self.exercise_drill(Path(folder), fault, "not safely stopped" if returning else error,
                                        returning=returning)

    def test_source_shutdown_after_failed_return(self):
        for fault, original in (("start_error", "partial restart"), ("probe_inspection", "Inspection failed"),
                                ("probe_both_failed", "Inspection failed")):
            for shutdown, error in ((None, original), ("running", "not safely stopped"),
                                    ("missing", "inventory changed"), ("restart", "restarted"),
                                    ("lost", "Source inspect failed"), ("unclean", "Unclean storage"),
                                    ("command", "Source stop failed"), ("command_running", "not safely stopped")):
                with self.subTest(fault=fault, shutdown=shutdown), TemporaryDirectory() as folder:
                    self.exercise_drill(Path(folder), fault, error, shutdown=shutdown)

    def exercise_drill(self, folder, fault, error, *, returning=False, shutdown=None):
        # Exercise the actual try/finally in drill, simulating only the services and archive.
        source, target = Mock(directory=folder), Mock(spec=local.Docker)
        source.ownership.return_value = {"container": deepcopy(self.rows)}
        (folder / "admin").write_text("fixture")
        rows = [stopped(name, f"{i:064x}") for i, name in enumerate(b01.STORAGE, 10)]
        target.ownership.return_value = {"container": rows}
        target.inspect.return_value = {"State": {"ExitCode": 0}}

        polls = 0

        def resume_copy():
            rows[0]["State"].update(Status="running", Running=True, StartedAt=RESTARTED)

        def wait(seconds):
            if not polls:
                return
            if returning and (fault != "probe_timeout" or polls == 45):
                resume_copy()
            if fault == "probe_interrupt":
                raise KeyboardInterrupt("interrupted")

        def source_call(*args, **kwargs):
            nonlocal polls
            if fault == "early_source_restarted" and "SAVE" in args:
                rows.clear()  # No recovery storage exists before bootstrap.
                raise ValueError("SAVE failed")
            if "SAVE" in args:
                if fault.startswith("save_"):
                    rows.clear()
                    return "ERR private" if fault == "save_error_reply" else ""
                return "OK"
            if "HGET" in args:
                polls += 1
                if fault == "target_during_probe":
                    resume_copy()
                if fault in ("probe_inspection", "probe_both_failed"):
                    target.ownership.side_effect = local.Blocked("Inspection failed")
                if fault in ("probe_error", "probe_both_failed"):
                    if returning:
                        resume_copy()
                    raise ValueError("HGET failed")
                if fault in ("probe_timeout", "probe_interrupt") or (fault == "probe_retry" and polls == 1):
                    return "queued"
                return "finished"
            return b"REDIS" if kwargs.get("raw") else ""

        source.call.side_effect = source_call

        def activate(*args):
            rows.extend(stopped(name, f"{i:064x}") for i, name in enumerate(("backend", "websocket"), 20))
            if fault == "partial_up":
                raise ValueError("partial activation")
            rows.append(stopped("frontend", "f" * 64))
            if fault == "replaced_redis":
                next(row for row in rows if row["Config"]["Labels"][SERVICE] == "redis-cache")["Id"] = "e" * 64

        target.compose.side_effect = activate
        files = io.BytesIO()
        cfg = json.dumps({"db_name": "saures_test_" + "a"*12, "db_password": "fixture"}).encode()
        with tarfile.open(fileobj=files, mode="w") as archive:
            info = tarfile.TarInfo(recovery["CONFIG"])
            info.size = len(cfg)
            archive.addfile(info, io.BytesIO(cfg))

        def sql(engine, db, script, *args):
            if engine is target and fault == "source_during_restore":
                source.ownership.return_value["container"][0]["State"]["StartedAt"] = RESTARTED
            if engine is target and fault in ("sql", "lost_db"):
                if fault == "lost_db":
                    rows.clear()
                raise ValueError("SQL failed")
            if isinstance(script, str):
                return b"1\n2\n" if engine is target else b"b01-bin.000002 50"
            return b"MASTER_LOG_FILE='b01-bin.000001', MASTER_LOG_POS=4 BINLOG"

        store = Mock()

        def save(path, lock, parts, start, end):
            (path / "binlog.sfrappe").write_bytes(b"fixture")
            store.read_parts.return_value = (parts, start, end)

        store.write_parts.side_effect = save
        profile = Mock(Docker=Mock(return_value=target), STORAGE=b01.STORAGE, SITE=b01.SITE)
        profile.verify_inventory.return_value = self.ids

        def start(*args):
            if fault == "target_live":
                rows[0]["State"].update(Status="running", Running=True, StartedAt=RESTARTED)
            if fault == "target_during_start":
                rows[0]["State"]["StartedAt"] = RESTARTED
            if fault == "start_error":
                raise ValueError("partial restart")
            return dict(self.ids, worker="c" * 64) if fault == "worker_replaced" else self.ids

        profile.start.side_effect = start
        lifecycle = Mock(Blocked=local.Blocked, stopped=local.stopped)

        def stop(engine, record):
            if engine is not source or not profile.start.called:
                return
            # A legitimate start changes StartedAt even when stop preserves every ID.
            inventory = source.ownership.return_value
            db = inventory["container"][0]["State"]
            db["StartedAt"] = RESTARTED
            if shutdown in ("running", "command_running"):
                db.update(Status="running", Running=True)
            elif shutdown == "missing":
                inventory["container"].pop()
            elif shutdown == "restart":
                source.ownership.side_effect = [deepcopy(inventory), inventory]
                db["StartedAt"] = "2026-12-29T10:02:00Z"
            elif shutdown == "unclean":
                db["ExitCode"] = 137
            elif shutdown == "lost":
                source.ownership.side_effect = local.Blocked("Source inspect failed")
            if shutdown in ("command", "command_running"):
                raise local.Blocked("Source stop failed")

        lifecycle.stop.side_effect = stop
        lifecycle.new_record.return_value = {"project": "target"}
        lifecycle.unseal.side_effect = local.Blocked("damage")
        if fault == "bootstrap":
            lifecycle.bootstrap_db.side_effect = ValueError("partial bootstrap")
        if fault == "source_changed":
            lifecycle.port_free.side_effect = lambda _: source.ownership.return_value["container"].clear()
        if fault in ("source_restarted", "early_source_restarted", "target_restarted"):
            service = rows[0] if fault == "target_restarted" else source.ownership.return_value["container"][0]
            lifecycle.port_free.side_effect = lambda _: service["State"].update(StartedAt=RESTARTED)
        if fault == "target_replaced":
            lifecycle.port_free.side_effect = lambda _: rows[0].update(Id="a" * 64)
        drill = recovery["drill"]

        def service_op(engine, record, lock, script, *args):
            return files.getvalue() if script == recovery["SNAPSHOT"] else b"{}"

        mocks = dict(b01=profile, local=lifecycle, b01_archive=store, sql=sql, op=service_op,
                     pending_probe=Mock(), get_login=Mock(), sleep=wait)
        expected = ValueError
        if fault == "probe_interrupt" and not returning:
            expected = KeyboardInterrupt
        if shutdown in ("command", "lost") or (
                shutdown is None and fault in ("probe_inspection", "probe_both_failed")):
            expected = local.Blocked
        with patch.dict(drill.__globals__, mocks), redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(expected, error) if error else nullcontext():
                drill(source, dict(self.record, token="a"*64), {"app_id": "fixture"})
        abort_start = returning or fault in ("target_during_start", "target_live", "target_during_probe",
                                             "worker_replaced", "start_error", "probe_inspection",
                                             "probe_both_failed")
        started = abort_start or fault in ("normal", "sql") or fault.startswith(("probe_", "save_"))
        if fault.startswith("save_"):
            self.assertFalse(any("cat" in call.args for call in source.call.call_args_list))
            store.write_parts.assert_not_called()
            lifecycle.bootstrap_db.assert_not_called()
        self.assertEqual(profile.start.call_count, int(started))
        self.assertEqual(sum(call.args[0] is source for call in lifecycle.stop.call_args_list),
                         1 + int(abort_start))
        if fault == "probe_retry":
            self.assertEqual(polls, 1 if returning else 2)
        if fault == "probe_timeout":
            self.assertEqual(polls, 45)
        if fault == "source_during_restore":
            target.compose.assert_not_called()
        if fault in ("partial_up", "replaced_redis"):
            mocks["get_login"].assert_not_called()


if __name__ == "__main__":
    unittest.main()
