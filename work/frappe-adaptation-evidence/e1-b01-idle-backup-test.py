"""Exercise B01 idle backup entirely in memory. All external operations are mocked."""
from contextlib import nullcontext
from copy import deepcopy
import gzip
import json
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import Mock, call, patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "SAURES-CRM-frappe" / "infra"))
host = runpy.run_path(str(HERE / "e1-b01-idle-backup.py"))
capture, cycle, Busy = host["capture"], host["cycle"], host["Busy"]
local, b01, archive, recovery = (host[key] for key in ("local", "b01", "archive", "r"))
IMAGE = "sha256:" + "a" * 64
PROJECT = "saures-frappe-0123456789ab"
LOCK = dict(app_id=IMAGE, app_tag=IMAGE)
NOW = 1770000000
POSITION = b"b01-bin.000006\t120\n"
DUMP = (b"-- CHANGE MASTER TO MASTER_LOG_FILE='b01-bin.000006', MASTER_LOG_POS=120;\n"
        b"-- SET GLOBAL gtid_slave_pos='0-11-203';\n")
EMPTY_RANGE = "No bounded binlog range"


def inventory():
    rows = {}
    services = dict(b01.STORAGE, **{name: (IMAGE, "frappe") for name in b01.SERVICES})
    for index, (name, (image, user)) in enumerate(services.items(), 1):
        networks = {PROJECT + "_local": {}}
        ports = {}
        if name == "frontend":
            networks[PROJECT + "_ingress"] = {}
            ports["8080/tcp"] = [{"HostIp": "127.0.0.1", "HostPort": "18811"}]
        rows[name] = dict(
            Id=str(index) * 64, Image=image,
            Config=dict(User=user, Entrypoint=["docker-entrypoint.sh"],
                        Labels={"com.docker.compose.service": name}),
            HostConfig=dict(Init=True, PortBindings=ports, CapDrop=["ALL"],
                            SecurityOpt=["no-new-privileges:true"]),
            NetworkSettings=dict(Networks=networks),
            State=dict(Running=True, Status="running", Paused=False, Restarting=False,
                       StartedAt="2026-01-01T00:00:00Z"))
    return rows


class IdleBackup(unittest.TestCase):
    def setUp(self):
        self.rows = inventory()
        self.owner = dict(project=PROJECT, image_id=IMAGE, kind="b01", stage="ready", restricted=True,
                          token="b" * 64, storage_ids={k: self.rows[k]["Id"] for k in b01.STORAGE})
        state = Path.cwd() / "infra" / "mock-state"
        self.source = Mock(directory=state / ("b01-" + IMAGE[7:19]))
        self.source.image.side_effect = lambda digest: {"Id": digest}
        self.source.ownership.return_value = {"container": list(self.rows.values())}
        self.trial = self.source.directory / "idle-trials"
        self.mkdir = self.enterContext(patch.object(Path, "mkdir", autospec=True))
        self.read_owner = Mock(return_value=deepcopy(self.owner))
        self.enterContext(patch.multiple(local, INFRA=state.parent, STATE=state, checked=lambda path: path,
                                         operation_lock=nullcontext, read_json=self.read_owner))
        self.clock, self.output = Mock(), Mock()
        self.clock.time.return_value = NOW
        self.enterContext(patch.dict(cycle.__globals__, time=self.clock, print=self.output))
        self.config = dict(saures_local_owner=self.owner["token"], db_name="saures_test_" + "b" * 12)
        self.files = [gzip.compress(b"files", mtime=i) for i in (1, 2)]
        self.publish = Mock(return_value="backup-0000000000")
        self.read = Mock(side_effect=self.read_back)
        self.enterContext(patch.multiple(archive, site_config=Mock(return_value=self.config),
                                         publish_backup=self.publish, read_snapshot=self.read))
        self.pending = Mock(return_value=True)
        self.position = Mock(return_value=POSITION)
        self.dump = Mock(return_value=DUMP)
        self.redis = Mock(return_value=b"rdb")
        self.journal = Mock(return_value=dict(snapshot=NOW, cutoff=NOW + 1, segments=1, transactions=3,
                                              binlog_due=NOW + 1 + archive.FRESH_SECONDS, read_back=True))
        self.ping = Mock()
        self.enterContext(patch.dict(recovery, BackupDocker=Mock(return_value=self.source),
                                     op=self.operation, pending_probe=self.pending, sql=self.position,
                                     database_dump=self.dump, queue_snapshot=self.redis,
                                     archive_binlog=self.journal, wait_ping=self.ping))

    def operation(self, engine, record, lock, script, **kwargs):
        self.assertIs(engine, self.source)
        if script == b01.CHECK:
            return b""
        self.assertEqual(script, recovery["SNAPSHOT"])
        return self.files.pop(0)

    def read_back(self, folder, image, snapshot, **kwargs):
        self.assertEqual((folder, image, snapshot), (self.trial, IMAGE, NOW))
        self.assertEqual(kwargs, dict(backup_only=True, owner=self.owner["token"]))
        return folder / self.publish.return_value, self.publish.call_args.args[2].copy(), NOW, NOW

    def reject_capture(self, error=ValueError, **kwargs):
        with self.assertRaises(error):
            capture(self.source, self.owner, LOCK, **kwargs)
        self.publish.assert_not_called()
        self.read.assert_not_called()

    def test_only_eligible_source(self):
        for change in (dict(stage="provisioning"), dict(kind="qualification"), dict(restricted=False),
                       dict(image_id="sha256:" + "f" * 64)):
            with self.subTest(change=change), patch.dict(self.owner, change):
                self.reject_capture()
        with patch.object(b01, "SITE", "other.invalid"):
            self.reject_capture()
        with patch.object(b01, "PORT", 1):
            self.reject_capture()
        with patch.object(self.source, "directory", self.trial):
            self.reject_capture()
        self.pending.assert_not_called()

    def test_wrong_project_rejected_before_backup(self):
        with self.assertRaises(ValueError):
            cycle(IMAGE, "saures-frappe-000000000000")
        self.pending.assert_not_called()
        self.publish.assert_not_called()

    def test_file_identity(self):
        for change in (dict(saures_local_owner="c" * 64), dict(db_name="other")):
            with self.subTest(change=change), patch.dict(self.config, change):
                self.reject_capture()
        self.dump.assert_not_called()

    def test_unstable_or_replaced_service(self):
        for change in (dict(Restarting=True), dict(Paused=True), dict(Status="exited"), dict(StartedAt="")):
            with self.subTest(change=change), patch.dict(self.rows["backend"]["State"], change):
                self.reject_capture()
        with patch.dict(self.rows["db"], Id="e" * 64):
            self.reject_capture(local.Blocked)
        self.pending.assert_not_called()

    def test_origin_drift_before_capture(self):
        origin = host["stable_inventory"](self.source, self.owner)
        with patch.dict(self.rows["backend"], Id="f" * 64):
            self.reject_capture(origin=origin)
        with patch.dict(self.rows["scheduler"]["State"], StartedAt="2026-01-01T00:01:00Z"):
            self.reject_capture(origin=origin)
        self.pending.assert_not_called()

    def test_cycle_rechecks_origin_before_capture(self):
        def replace_backend(*args, **kwargs):
            self.rows["backend"]["Id"] = "f" * 64
            return capture(*args, **kwargs)

        with patch.dict(cycle.__globals__, capture=replace_backend), self.assertRaises(ValueError):
            cycle(IMAGE, PROJECT)
        self.pending.assert_not_called()
        self.publish.assert_not_called()

    def test_restart_during_capture(self):
        def restart_worker(*args, **kwargs):
            self.rows["worker"]["State"].update(StartedAt="changed")
            return b"rdb"

        self.redis.side_effect = restart_worker
        self.reject_capture()
        self.redis.assert_called_once()

    def test_owner_changed_before_publication(self):
        self.read_owner.return_value["project"] = "saures-frappe-000000000000"
        self.reject_capture()
        self.read_owner.assert_called_once()

    def test_files_changed(self):
        self.files[1] = gzip.compress(b"different")
        self.reject_capture(Busy)

    def test_database_moved_before_or_after_dump(self):
        moved = b"b01-bin.000006\t121\n"
        for positions in ([moved], [POSITION, moved], [POSITION, b"b01-bin.000007\t120\n"]):
            with self.subTest(positions=positions):
                self.files = [gzip.compress(b"files")] * 2
                self.position.side_effect = positions
                self.reject_capture(Busy)

    def test_busy_at_every_queue_check(self):
        for index in range(5):
            with self.subTest(index=index):
                self.pending.reset_mock()
                self.pending.side_effect = [True] * index + [False]
                self.files = [gzip.compress(b"files")] * 2
                self.reject_capture(Busy)
                check = call(self.source, self.owner["storage_ids"]["redis-queue"], draining=True)
                self.assertEqual(self.pending.call_args_list, [check] * (index + 1))

    def test_dump_failure_aborts_without_retry(self):
        self.dump.side_effect = local.Blocked("dump failed")
        with self.assertRaises(local.Blocked):
            cycle(IMAGE, PROJECT)
        self.dump.assert_called_once()
        self.publish.assert_not_called()
        self.clock.sleep.assert_not_called()

    def test_busy_stops_after_four_attempts(self):
        self.pending.return_value = False
        with self.assertRaises(Busy):
            cycle(IMAGE, PROJECT)
        self.assertEqual(self.pending.call_count, 4)
        self.assertEqual(self.clock.sleep.call_args_list, [call(8)] * 3)
        self.publish.assert_not_called()
        self.journal.assert_not_called()

    def test_publication_error_never_reports_snapshot(self):
        self.publish.side_effect = OSError("write failed")
        with self.assertRaises(OSError):
            cycle(IMAGE, PROJECT)
        self.publish.assert_called_once()
        self.read.assert_not_called()
        self.output.assert_not_called()
        self.journal.assert_not_called()
        self.clock.sleep.assert_not_called()

    def test_bad_read_back_cannot_proceed(self):
        def changed(*args, **kwargs):
            folder, parts, start, end = self.read_back(*args, **kwargs)
            return folder, dict(parts, rdb=b"changed"), start, end

        self.read.side_effect = changed
        with self.assertRaisesRegex(ValueError, "Read-back mismatch"):
            cycle(IMAGE, PROJECT)
        self.publish.assert_called_once()
        self.read.assert_called_once()
        self.journal.assert_not_called()
        self.output.assert_not_called()

    def test_verified_trial_after_transient_activity(self):
        first = self.files[0]
        self.pending.side_effect = [False] + [True] * 5
        self.journal.side_effect = [ValueError(EMPTY_RANGE), self.journal.return_value]
        result = cycle(IMAGE, PROJECT)
        self.assertIs(result["trial"], True)
        self.assertEqual((result["event"], result["poll"], result["read_back"]), ("complete", 2, True))
        self.assertEqual(json.loads(self.output.call_args.args[0])["attempt"], 2)
        self.assertIs(json.loads(self.output.call_args.args[0])["trial"], True)
        self.assertEqual(self.clock.sleep.call_args_list, [call(8), call(20)])
        self.mkdir.assert_called_once_with(self.trial, mode=0o700, exist_ok=True)
        self.publish.assert_called_once()
        folder, lock, parts, snapshot = self.publish.call_args.args
        self.assertEqual((folder, lock, snapshot), (self.trial, LOCK, NOW))
        self.assertEqual((parts["files"], gzip.decompress(parts["dump"]), parts["rdb"]), (first, DUMP, b"rdb"))
        self.read.assert_called_once()
        self.assertEqual(self.journal.call_args_list, [call(self.source, self.owner, LOCK, NOW, trial=True)] * 2)
        self.ping.assert_called_once()

    def test_empty_journal_has_bounded_wait(self):
        self.journal.side_effect = ValueError(EMPTY_RANGE)
        with self.assertRaisesRegex(ValueError, EMPTY_RANGE):
            cycle(IMAGE, PROJECT)
        self.assertEqual(self.journal.call_count, 8)
        self.assertEqual(self.clock.sleep.call_args_list, [call(20)] * 7)
        self.publish.assert_called_once()
        self.read.assert_called_once()
        self.ping.assert_not_called()

    def test_unavailable_journal_is_not_an_empty_range(self):
        self.journal.side_effect = ValueError("No binlog boundary")
        with self.assertRaisesRegex(ValueError, "No binlog boundary"):
            cycle(IMAGE, PROJECT)
        self.journal.assert_called_once()
        self.clock.sleep.assert_not_called()
        self.ping.assert_not_called()

    def test_unverified_journal(self):
        self.journal.return_value["read_back"] = False
        with self.assertRaises(ValueError):
            cycle(IMAGE, PROJECT)
        self.ping.assert_not_called()

    def test_journal_requires_at_least_one_transaction(self):
        self.journal.return_value["transactions"] = 0
        with self.assertRaises(ValueError):
            cycle(IMAGE, PROJECT)
        self.ping.assert_not_called()

    def test_restart_during_final_check(self):
        self.ping.side_effect = lambda *a, **k: self.rows["websocket"]["State"].update(StartedAt="changed")
        with self.assertRaises(ValueError):
            cycle(IMAGE, PROJECT)
        self.ping.assert_called_once()

    def test_expired_after_final_check(self):
        def expire(*args, **kwargs):
            self.clock.time.return_value = NOW + archive.FRESH_SECONDS

        self.ping.side_effect = expire
        with self.assertRaises(ValueError):
            cycle(IMAGE, PROJECT)
        self.ping.assert_called_once()


if __name__ == "__main__":
    unittest.main()
