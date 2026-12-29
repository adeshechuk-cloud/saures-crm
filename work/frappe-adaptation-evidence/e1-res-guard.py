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


def stopped(service, ident):
    return {"Config": {"Labels": {SERVICE: service}}, "Id": ident,
            "HostConfig": {"RestartPolicy": {"Name": "no"}},
            "State": {"Status": "exited", "Running": False, "Restarting": False, "ExitCode": 0}}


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
                      {"Restarting": True}, {"ExitCode": 137}):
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

    def exercise_drill(self, folder, fault, error):
        # Exercise the actual try/finally in drill, simulating only the services and archive.
        source, target = Mock(directory=folder), Mock(spec=local.Docker)
        source.ownership.return_value = {"container": deepcopy(self.rows)}
        source.call.side_effect = lambda *a, **kw: b"REDIS" if kw.get("raw") else (
            "finished" if "HGET" in a else "")
        (folder / "admin").write_text("fixture")
        rows = [stopped(name, f"{i:064x}") for i, name in enumerate(b01.STORAGE, 10)]
        target.ownership.return_value = {"container": rows}
        target.inspect.return_value = {"State": {"ExitCode": 0}}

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
        lifecycle = Mock(Blocked=local.Blocked, stopped=local.stopped)
        lifecycle.new_record.return_value = {"project": "target"}
        lifecycle.unseal.side_effect = local.Blocked("damage")
        if fault == "bootstrap":
            lifecycle.bootstrap_db.side_effect = ValueError("partial bootstrap")
        if fault == "source_changed":
            lifecycle.port_free.side_effect = lambda _: source.ownership.return_value["container"].clear()
        drill = recovery["drill"]

        def service_op(engine, record, lock, script, *args):
            return files.getvalue() if script == recovery["SNAPSHOT"] else b"{}"

        mocks = dict(b01=profile, local=lifecycle, b01_archive=store, sql=sql, op=service_op,
                     pending_probe=Mock(), get_login=Mock())
        with patch.dict(drill.__globals__, mocks), redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(ValueError, error) if error else nullcontext():
                drill(source, dict(self.record, token="a"*64), {"app_id": "fixture"})
        self.assertEqual(profile.start.call_count, int(fault in ("normal", "sql")))
        if fault in ("partial_up", "replaced_redis"):
            mocks["get_login"].assert_not_called()


if __name__ == "__main__":
    unittest.main()
