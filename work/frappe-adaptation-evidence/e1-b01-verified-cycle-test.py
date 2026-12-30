"""Exercise the actual idle/restore pipeline with synthetic in-memory services and parts."""
from contextlib import contextmanager, redirect_stdout
import gzip
import hashlib
import io
import json
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
fixtures = runpy.run_path(str(HERE / "e1-b01-idle-backup-test.py"))
module = runpy.run_path(str(HERE / "e1-b01-verified-cycle.py"))
verify, replay = module["verified_cycle"], module["replay"]
local, archive = module["local"], module["archive"]
IMAGE, PROJECT, NOW = (fixtures[name] for name in ("IMAGE", "PROJECT", "NOW"))
TAIL = (b"-- B01 cutoff b01-bin.000006 641 0-11-206\n"
        b"#event CRC32 0xabcdef01 Table_map: `saures_test_bbbbbbbbbbbb`.`tabUser` mapped to number 23\n")


class VerifiedCycle(unittest.TestCase):
    def setUp(self):
        # Reuse the idle tests' mocks for all source operations, including publication.
        self.src = fixtures["IdleBackup"]()
        self.addCleanup(self.src.doCleanups)
        self.src.setUp()
        self.src.clock.monotonic.return_value = 10
        self.src.journal.return_value.update(image=IMAGE, source=PROJECT, archive=self.src.publish.return_value,
                                             cutoff=NOW + 2)
        self.src.clock.time.side_effect = [NOW] + [NOW + 2] * 40
        self.src.read_owner.side_effect = lambda path: self.src.read_owner.return_value.copy()
        self.enterContext(patch.dict(verify.__globals__, idle=fixtures["host"], recovery=fixtures["recovery"],
                                     time=self.src.clock))
        self.held = False
        self.enterContext(patch.object(local, "operation_lock", self.lock))
        self.tail = self.enterContext(patch.object(archive, "read_tail", return_value=gzip.compress(TAIL)))
        self.enterContext(patch.object(replay["b01"], "Docker", return_value=self.src.source))
        self.dst = dict(project="saures-frappe-aaaaaaaaaaaa", image_id=IMAGE)
        network = self.dst["project"] + "_local"
        self.copy = fixtures["inventory"]()
        self.copy = {k: self.copy[k] for k in (*replay["b01"].STORAGE, "backend")}
        for index, row in enumerate(self.copy.values(), 1):
            row["Id"] = "a" + str(index) * 63
            row["NetworkSettings"]["Networks"] = {network: {}}
            row["HostConfig"]["RestartPolicy"] = {"Name": "no"}
        self.storage = {k: self.copy[k]["Id"] for k in replay["b01"].STORAGE}
        self.target = Mock()
        self.target.ownership.return_value = dict(container=list(self.copy.values()),
                                                  network=[dict(Name=network, Internal=True)])
        self.target.call.return_value = b"rdb"
        self.sql = Mock(return_value=b"0-11-206")
        self.target_queue = Mock(return_value=True)
        self.after_stop = Mock()
        self.groups = {str(i): [1, "digest"] for i in range(24)}
        live = {k: row["Id"] for k, row in self.src.rows.items()}
        self.enterContext(patch.dict(replay["lab"], active_site=Mock(return_value=live),
                                     disposable=self.disposable, check_storage=Mock(return_value=self.storage),
                                     probe=self.probe))
        self.enterContext(patch.dict(replay["r"], restore_site_queue=Mock(), pending_probe=self.target_queue))
        self.enterContext(patch.dict(replay["restore"].__globals__, sql=self.sql, emit=Mock(),
                                     exercise_dependencies=Mock(side_effect=AssertionError)))

    @contextmanager
    def lock(self):
        self.assertFalse(self.held, "Nested lifecycle lock")
        self.held = True
        try:
            yield
        finally:
            self.held = False

    @contextmanager
    def disposable(self, lock, name, excluded):
        self.assertFalse(self.held)
        self.assertEqual((name, excluded), ("recovery", {PROJECT}))
        try:
            yield self.target, self.dst, self.storage
        finally:
            for row in self.copy.values():
                row["State"].update(Status="exited", Running=False, ExitCode=0)
            self.after_stop()

    def probe(self, engine, record, lock, script, stage, **kwargs):
        if stage == "source_inventory":
            self.assertIs(engine, self.src.source)
            return self.groups
        self.assertIs(engine, self.target)
        return {"safety": {"closed": True}, "inventory": self.groups, "http": {"http": 200}}[stage]

    def reject(self):
        with self.assertRaises((ValueError, local.Blocked)):
            verify(IMAGE, PROJECT)
        self.assertFalse(self.held)

    def test_exact_trial_without_interruption(self):
        result = verify(IMAGE, PROJECT)
        self.assertEqual((result["event"], result["services"], result["groups"]), ("trial_verified", 8, 24))
        self.assertTrue(result["trial"] and result["https"] and result["copy_stopped"])
        self.assertFalse(result["promoted"])
        self.assertEqual((result["snapshot"], result["cutoff"], result["final_sequence"]), (NOW, NOW + 2, 206))
        self.assertEqual(result["journal_sha256"], hashlib.sha256(self.tail.return_value).hexdigest())
        self.assertEqual(result["backup_sha256"], {k: hashlib.sha256(v).hexdigest()
                                                    for k, v in self.src.publish.call_args.args[2].items()})
        self.assertEqual(self.tail.call_count, 3)
        for args, kwargs in self.tail.call_args_list:
            self.assertEqual((args[0].parent, args[-2:]), (self.src.trial, (NOW, NOW + 2)))
        self.assertEqual(self.src.ping.call_count, 2)
        self.assertEqual(self.target_queue.call_count, 2)
        self.assertEqual(self.target.compose.call_args.args[-1], "backend")
        self.src.source.call.assert_not_called()
        self.src.source.compose.assert_not_called()
        self.after_stop.assert_called_once()
        self.assertNotIn(self.src.owner["token"], json.dumps(result))
        self.assertNotIn("backup_due", result)
        self.assertNotIn("binlog_due", result)

    def test_source_drift_at_selection(self):
        replay["lab"]["active_site"].return_value["backend"] = "d" * 64
        self.reject()
        self.sql.assert_not_called()

    def test_ambiguous_generation(self):
        self.src.journal.return_value["archive"] = "backup-abcdef0123"
        self.reject()
        self.sql.assert_not_called()

    def test_different_payload_after_capture(self):
        def changed(*args, **kwargs):
            folder, parts, start, end = self.src.read_back(*args, **kwargs)
            if self.src.read.call_count > 1:
                parts["rdb"] = b"changed"
            return folder, parts, start, end

        self.src.read.side_effect = changed
        self.reject()
        self.sql.assert_not_called()

    def test_replaced_tail_before_import(self):
        self.tail.side_effect = [self.tail.return_value, gzip.compress(TAIL + b"\n")]
        self.reject()
        self.sql.assert_not_called()

    def test_replaced_tail_after_stop(self):
        self.tail.side_effect = [self.tail.return_value] * 2 + [gzip.compress(TAIL + b"\n")]
        self.reject()
        self.after_stop.assert_called_once()

    def test_unexpected_journal_count(self):
        self.src.journal.return_value["transactions"] = 4
        self.reject()
        self.sql.assert_not_called()

    def test_future_cutoff_is_rejected(self):
        self.src.journal.return_value["cutoff"] = NOW + 60
        self.reject()
        self.sql.assert_not_called()

    def test_source_queue_active_before_import(self):
        self.src.pending.side_effect = [True] * 5 + [False]
        self.reject()
        self.sql.assert_not_called()

    def test_wrong_final_gtid(self):
        self.sql.return_value = b"0-11-205"
        self.reject()
        self.target.compose.assert_not_called()

    def test_inventory_mismatch(self):
        del self.groups["23"]
        self.reject()
        self.target.compose.assert_not_called()

    def test_target_queue_active(self):
        self.target_queue.side_effect = [True, ValueError("busy")]
        self.reject()
        self.after_stop.assert_called_once()

    def test_copy_not_stopped(self):
        self.after_stop.side_effect = lambda: self.copy["db"]["State"].update(Status="running", Running=True)
        self.reject()

    def test_copy_restarted_while_stopping(self):
        self.after_stop.side_effect = lambda: self.copy["backend"]["State"].update(StartedAt="2026-01-01T01:00:00Z")
        self.reject()

    def test_same_id_source_restart(self):
        self.after_stop.side_effect = lambda: self.src.rows["worker"]["State"].update(StartedAt="changed")
        self.reject()

    def test_replaced_source(self):
        self.after_stop.side_effect = lambda: self.src.rows["frontend"].update(Id="d" * 64)
        self.reject()

    def test_changed_owner(self):
        self.after_stop.side_effect = lambda: self.src.read_owner.return_value.update(token="f" * 64)
        self.reject()

    def test_source_queue_active_on_return(self):
        self.src.pending.side_effect = [True] * 6 + [False]
        self.reject()
        self.after_stop.assert_called_once()

    def test_final_https_fails(self):
        self.src.ping.side_effect = [None, local.Blocked("offline")]
        self.reject()
        self.after_stop.assert_called_once()

    def test_expires_during_restore(self):
        def expire():
            self.src.clock.time.side_effect = None
            self.src.clock.time.return_value = NOW + archive.FRESH_SECONDS

        self.after_stop.side_effect = expire
        self.reject()
        self.after_stop.assert_called_once()

    def detached(self, reference, returned, *, changed_part=False):
        folder = local.STATE / ".returned-mock"
        ref = Mock()
        ref.call.return_value = b"rdb"
        record = dict(self.dst, project="saures-frappe-cccccccccccc")
        rows = [dict(row, Id="c" + row["Id"][1:], State=row["State"].copy(),
                     NetworkSettings=dict(Networks={record["project"] + "_local": {}}))
                for key, row in self.copy.items() if key in self.storage]
        ids = {row["Config"]["Labels"]["com.docker.compose.service"]: row["Id"] for row in rows}
        ref.ownership.return_value = dict(container=rows)
        dump = gzip.compress(fixtures["DUMP"])

        def read(root, image, snapshot, **kwargs):
            self.assertEqual(root, folder if self.src.read.call_count == 1 else self.src.source.directory)
            self.assertEqual((image, snapshot), (IMAGE, NOW))
            self.assertEqual(kwargs, dict(backup_only=True, owner=self.src.owner["token"]))
            data = b"different" if changed_part and root != folder else b"rdb"
            parts = dict(files=self.src.files[0], dump=dump, rdb=data)
            return root / self.src.publish.return_value, parts, NOW, NOW

        @contextmanager
        def pair(lock, name, excluded):
            self.assertFalse(self.held)
            if name == "reference":
                self.assertEqual(excluded, {PROJECT})
                try:
                    yield ref, record, ids
                finally:
                    for row in rows:
                        row["State"].update(Status="exited", Running=False, ExitCode=0)
            else:
                self.assertEqual(excluded, {PROJECT, record["project"]})
                ref.ownership.assert_called_once_with(record)  # Reference stop verified first.
                ref.compose.assert_not_called()
                with self.disposable(lock, name, excluded - {record["project"]}) as copy:
                    yield copy

        def probe(engine, owner, lock, script, stage, **kwargs):
            if engine is ref:
                return {"safety": {"closed": True}, "inventory": reference}[stage]
            if engine is self.target and stage == "inventory":
                return returned
            return self.probe(engine, owner, lock, script, stage, **kwargs)

        def storage(engine, owner):
            return ids if engine is ref else self.storage

        self.src.read.side_effect = read
        with patch.object(Path, "is_dir", return_value=True), \
                patch.dict(replay["lab"], disposable=pair, probe=probe, check_storage=storage):
            return replay["restore"](fixtures["LOCK"], PROJECT, NOW, NOW + 2, trial=True,
                                     verify_trial=Mock(), detached=folder)

    def test_detached_accepts_historical_pair_despite_live_changes(self):
        historical = self.groups | {"0": [2, "historical"]}
        result = self.detached(historical, historical.copy())
        self.assertEqual((result["groups"], result["live_differences"]), (24, 1))
        self.assertTrue(result["copy_stopped"] and result["reference_stopped"])
        self.assertEqual(self.sql.call_count, 6)
        self.assertEqual(self.target_queue.call_count, 3)
        self.assertEqual(self.target.compose.call_args.args[-1], "backend")
        self.src.source.compose.assert_not_called()

    def test_detached_rejects_pair_mismatch_even_when_returned_matches_live(self):
        with self.assertRaisesRegex(ValueError, "Inventory mismatch"):
            self.detached(self.groups | {"0": [1, "other digest"]}, self.groups)
        self.target.compose.assert_not_called()
        self.after_stop.assert_called_once()

    def test_detached_rejects_unexpected_group_in_both_copies(self):
        wrong = self.groups.copy()
        wrong["unexpected"] = wrong.pop("0")
        with self.assertRaisesRegex(ValueError, "Incomplete reference inventory"):
            self.detached(wrong, wrong.copy())
        self.target.call.assert_not_called()
        self.target.compose.assert_not_called()

    def test_detached_rejects_changed_original_before_import(self):
        with self.assertRaisesRegex(ValueError, "Returned generation differs from original"):
            self.detached(self.groups, self.groups, changed_part=True)
        self.sql.assert_not_called()
        self.target.compose.assert_not_called()

    def test_single_success_json(self):
        stream = io.StringIO()
        with patch.object(sys, "argv", ["cycle", "--image", IMAGE, "--project", PROJECT]), \
                patch.object(module["os"], "umask"), redirect_stdout(stream):
            self.assertEqual(module["main"](), 0)
        self.assertEqual(json.loads(stream.getvalue())["event"], "trial_verified")
        self.assertNotIn(self.src.owner["token"], stream.getvalue())

    def test_no_secrets_in_error_json(self):
        stream = io.StringIO()
        with patch.object(sys, "argv", ["cycle", "--image", IMAGE, "--project", PROJECT]), \
                patch.object(module["os"], "umask"), redirect_stdout(stream):
            self.src.dump.side_effect = ValueError(self.src.owner["token"])
            self.assertEqual(module["main"](), 1)
        self.assertEqual(json.loads(stream.getvalue()), dict(event="trial_failed", trial=True,
                                                              promoted=False, error="ValueError"))


if __name__ == "__main__":
    unittest.main()
