"""Offline B01 journal, backend inventory and recovery exercise checks."""
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "SAURES-CRM-frappe" / "infra"))
host = runpy.run_path(str(HERE / "e1-b01-restore.py"))
replay_sql, local, b01 = host["replay_sql"], host["local"], host["b01"]

DB = "saures_test_abcdef012345"
HEADER = b"-- B01 cutoff b01-bin.000006 641 0-11-203\n"
PROOF = (b"-- B01 event b01-bin.000006 100 160 Gtid 01234567\n"
         b"-- B01 event b01-bin.000006 160 219 Table_map 89abcdef\n")
PROLOGUE = b"/*!50530 SET @@SESSION.PSEUDO_SLAVE_MODE=1*/;\nDELIMITER /*!*/;\n# at 4\n"
MAP = b"#261230 18:31:45 server id 11  end_log_pos 219 CRC32 0x89abcdef\tTable_map: `saures_test_abcdef012345`.`tabUser` mapped to number 23\n"


class ReplaySQL(unittest.TestCase):
    def test_preserve_sql_with_or_without_proof(self):
        sql = PROLOGUE + MAP + MAP.replace(b"tabUser", b"tabContact") + b"COMMIT/*!*/;\n"
        for proof in (b"", PROOF):
            with self.subTest(proof=bool(proof)):
                self.assertEqual(replay_sql(HEADER + proof + sql, DB), (sql, 203))

    def test_reject_foreign_or_missing_maps(self):
        foreign = MAP.replace(b"abcdef012345", b"abcdef012346")
        for maps in (b"", foreign, MAP + foreign, MAP + foreign.replace(b"\t", b"  ")):
            with self.subTest(maps=maps), self.assertRaises(ValueError):
                replay_sql(HEADER + PROOF + PROLOGUE + maps, DB)

    def test_reject_invalid_database(self):
        with self.assertRaises(ValueError):
            replay_sql(HEADER + MAP.replace(DB.encode(), b"other"), "other")

    def test_reject_invalid_boundary(self):
        for header in (b"", HEADER.replace(b"0-11-", b"0-12-"), HEADER.replace(b" 641 ", b" 0 "),
                       HEADER.replace(b"000006", b"6"), HEADER.replace(b"203\n", b"203 extra\n")):
            with self.subTest(header=header), self.assertRaises(ValueError):
                replay_sql(header + PROLOGUE + MAP, DB)


class RecoveryBackend(unittest.TestCase):
    def setUp(self):
        self.lock = {"app_id": "sha256:" + "a" * 64}
        self.dst = dict(project="saures-frappe-0123456789ab", image_id=self.lock["app_id"],
                        kind="b01", stage="provisioning")
        self.enterContext(patch.object(local, "STATE", local.INFRA / "mock-state"))
        self.engine = Mock(directory=local.STATE / ("e033-recovery-" + "c" * 16))
        network = self.dst["project"] + "_local"
        self.rows = {}
        services = dict(b01.STORAGE, backend=(self.dst["image_id"], "frappe"))
        for index, (name, (image, user)) in enumerate(services.items(), 1):
            self.rows[name] = dict(
                Id=str(index) * 64, Image=image,
                Config=dict(User=user, Entrypoint=["docker-entrypoint.sh"],
                            Labels={"com.docker.compose.service": name}),
                HostConfig=dict(PortBindings={}, CapDrop=["ALL"], SecurityOpt=["no-new-privileges:true"]),
                NetworkSettings=dict(Networks={network: {}}),
                State=dict(Status="running", Running=True, Paused=False, Restarting=False,
                           StartedAt="2026-12-30T00:00:00Z"))
        self.engine.ownership.return_value = dict(container=list(self.rows.values()),
                                                  network=[dict(Name=network, Internal=True)])
        self.hosts = {name: row["Id"] for name, row in self.rows.items()}
        self.storage = {name: self.hosts[name] for name in b01.STORAGE}
        self.engine.call.side_effect = self.command
        self.engine.inspect.return_value = {"State": {"Status": "exited", "ExitCode": 0}}
        self.unavailable = None
        self.rq = b"IDLE\n"
        self.probe = Mock(return_value={"http": 200})

    def command(self, action, *args, **kwargs):
        if action == "stop":
            self.assertIsNone(self.unavailable)
            self.unavailable = args[-1]
        elif action == "start":
            self.assertEqual(self.unavailable, args[0])
            row, = [r for r in self.rows.values() if r["Id"] == args[0]]
            row["State"]["StartedAt"] = "2026-12-30T00:02:00Z"
            self.unavailable = None
        else:
            self.assertEqual(action, "exec")
            if args[0] == self.unavailable:
                raise local.Blocked("Simulated outage")
            if "EVAL_RO" in args:
                return self.rq
            return "1" if args[1] == "mariadb" else "PONG"

    def inventory(self):
        return host["backend_inventory"](self.engine, self.dst, self.storage)

    def test_compare_start_times_even_when_ids_are_unchanged(self):
        original = self.inventory()
        self.assertEqual(original[0], self.hosts)
        self.assertEqual(self.inventory(), original)
        for name, row in self.rows.items():
            with self.subTest(service=name), patch.dict(row["State"], StartedAt="2026-12-30T00:01:00Z"):
                current = self.inventory()
                self.assertEqual(current[0], original[0])
                self.assertNotEqual(current, original)

    def test_reject_transitional_or_unknown_state(self):
        for name, row in self.rows.items():
            for change in (dict(Restarting=True), dict(Status="restarting"), dict(StartedAt=""),
                           dict(Paused=True), dict(Running=False)):
                with self.subTest(service=name, change=change), patch.dict(row["State"], change):
                    with self.assertRaises(ValueError):
                        self.inventory()

    def exercise(self):
        run = host["exercise_dependencies"]
        with patch.dict(host["lab"], probe=self.probe), \
                patch.dict(run.__globals__, emit=Mock()), patch.object(host["time"], "sleep", side_effect=AssertionError):
            run(self.engine, self.dst, self.lock, self.storage, self.hosts)

    def transitions(self):
        return [(c.args[0], c.args[-1]) for c in self.engine.call.call_args_list if c.args[0] in ("stop", "start")]

    def assert_no_interruption(self, *, before_probe=True):
        self.engine.call.reset_mock()
        self.probe.reset_mock()
        with self.assertRaises((ValueError, local.Blocked)):
            self.exercise()
        self.assertEqual(self.transitions(), [])
        if before_probe:
            self.engine.call.assert_not_called()
            self.probe.assert_not_called()

    def test_wrong_profile_or_project_never_stops_storage(self):
        for change in (dict(stage="ready"), dict(kind="qualification"), dict(image_id="sha256:" + "b" * 64),
                       dict(project="saures-frappe-000000000000")):
            with self.subTest(change=change), patch.dict(self.dst, change):
                self.assert_no_interruption()
        for directory in (local.STATE / ("b01-" + "a" * 12), local.STATE / ("e033-seed-" + "c" * 16),
                          local.STATE / "elsewhere" / self.engine.directory.name):
            with self.subTest(directory=directory), patch.object(self.engine, "directory", directory):
                self.assert_no_interruption()

    def test_wrong_service_or_busy_queue_never_stops_storage(self):
        for name in tuple(self.hosts):
            with self.subTest(service=name), patch.dict(self.hosts, {name: "f" * 64}):
                self.assert_no_interruption()
        with patch.dict(self.engine.ownership.return_value["network"][0], Internal=False):
            self.assert_no_interruption()
        self.rq = b"BUSY\n"
        self.assert_no_interruption(before_probe=False)
        self.probe.assert_called_once()

    def test_inventory_changed_during_first_probe(self):
        def replace_backend(*args, **kwargs):
            self.rows["backend"]["Id"] = "e" * 64
            return {"http": 200}

        self.probe.side_effect = replace_backend
        self.assert_no_interruption(before_probe=False)
        self.probe.assert_called_once()

    def test_same_id_restart_during_first_probe(self):
        def restart(*args, **kwargs):
            self.rows["backend"]["State"]["StartedAt"] = "2026-12-30T00:01:00Z"
            return {"http": 200}

        self.probe.side_effect = restart
        self.assert_no_interruption(before_probe=False)
        self.probe.assert_called_once()

    def test_no_second_outage_after_unexpected_restart(self):
        def restart(*args, **kwargs):
            if self.unavailable:
                self.rows["redis-cache"]["State"]["StartedAt"] = "2026-12-30T00:01:00Z"
            return {"http": 200}

        self.probe.side_effect = restart
        with self.assertRaises(ValueError):
            self.exercise()
        self.assertEqual(self.transitions(), [("stop", self.hosts["db"]), ("start", self.hosts["db"])])

    def test_only_one_dependency_at_a_time(self):
        self.exercise()
        self.assertEqual(self.transitions(), [(operation, self.hosts[name]) for name in ("db", "redis-queue")
                                              for operation in ("stop", "start")])
        self.assertIsNone(self.unavailable)


if __name__ == "__main__":
    unittest.main()
