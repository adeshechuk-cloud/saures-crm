"""Exercise the real B01 deadline and selection code on an in-memory file tree."""
from contextlib import redirect_stdout
from fnmatch import fnmatchcase
import io
import json
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "SAURES-CRM-frappe" / "infra"))
script = runpy.run_path(str(HERE / "e1-b01-continuity.py"))
archive, local, b01 = (script[k] for k in ("archive", "local", "b01"))
IMAGE = "sha256:" + "a" * 64
PROJECT = "saures-frappe-012345abcdef"
NOW = 1800000000


class Continuity(unittest.TestCase):
    def setUp(self):
        tree = self.tree = {}

        class MemoryPath(type(Path())):
            def glob(path, pattern):
                if path in tree:
                    return [path / f"binlog-{n}.sfrappe" for n in tree[path]["tails"]]
                return [p for p in tree if p.parent == path and fnmatchcase(p.name, pattern)]

            def is_symlink(path):
                return tree.get(path, {}).get("symlink", False)

            def is_dir(path):
                return path in tree

            def exists(path):
                return path in tree or path.name == "owner.json"

            def stat(path):
                return SimpleNamespace(st_mtime=tree[path.parent]["mtime"])

        state = MemoryPath("/mock/b01")
        self.root = state / ("b01-" + IMAGE[7:19])
        self.record = dict(kind="b01", image_id=IMAGE, project=PROJECT, token="d" * 64,
                           restricted=True, stage="ready")
        self.now = NOW
        self.enterContext(patch.object(script["time"], "time", lambda: self.now))
        self.enterContext(patch.multiple(local, INFRA=Path.cwd() / "infra", STATE=state,
                                         read_json=lambda path: self.record.copy(), checked=lambda p: p))
        self.read_tail = Mock(side_effect=self.tail)
        self.enterContext(patch.multiple(archive, capture_lock=self.header, read_parts=self.parts,
                                         read_tail=self.read_tail, read_key=Mock(side_effect=AssertionError)))

    def add(self, seconds=200, age=100, *, parent=None, prefix="backup"):
        path = (parent or self.root) / f"{prefix}-{len(self.tree):010x}"
        self.tree[path] = dict(start=NOW-seconds, mtime=NOW-1,
                               parts=dict(files=b"files", dump=b"database", rdb=b"queue"),
                               tails={} if age is None else {NOW-age: b"journal"})
        return path

    def header(self, folder, lock):
        start = self.tree[folder]["start"]
        return dict(lock, snapshot=start, cutoff=start)

    def parts(self, folder, lock, *, owner):
        self.assertEqual(self.record["token"], owner)
        item = self.tree[folder]
        if not item["parts"]:
            raise ValueError("Invalid backup")
        return item["parts"].copy(), item["start"], item["start"]

    def tail(self, folder, lock, parts, snapshot, cutoff):
        item = self.tree[folder]
        self.assertEqual((parts, snapshot), (item["parts"], item["start"]))
        payload = item["tails"].get(cutoff)
        if not payload:
            raise ValueError("Invalid journal")
        return payload

    def run_cli(self, *args):
        buf = io.StringIO()
        with patch.object(sys, "argv", ["continuity", "--image", IMAGE, "--project", PROJECT, *args]), \
                redirect_stdout(buf):
            status = script["main"]()
        self.assertNotIn(self.record["token"], buf.getvalue())
        self.assertNotIn(str(self.root), buf.getvalue())
        return status, json.loads(buf.getvalue())

    def pin(self):
        status, report = self.run_cli()
        self.assertEqual(status, 0)
        return ("--snapshot", str(report["snapshot"]), "--cutoff", str(report["cutoff"]),
                "--pair-sha256", report["pair_sha256"])

    def test_standalone_uses_the_invoking_stand(self):
        # The evidence scripts may live in a checkout separate from the stand.
        with patch.object(Path, "cwd", return_value=Path("/mock/stand")), patch.object(sys, "path", sys.path.copy()):
            runpy.run_path(str(HERE / "e1-b01-continuity.py"))
            self.assertEqual(sys.path[1], "/mock/stand/infra")

    def test_new_full_backup_cannot_extend_previous_pair(self):
        self.add(seconds=240)
        self.add(seconds=20, age=None)
        self.assertEqual(archive.deadlines(self.root, IMAGE), (NOW+880, NOW+800))
        code, result = self.run_cli("--for-window")
        self.assertEqual(code, 0)
        self.assertEqual((result["snapshot"], result["cutoff"]), (NOW-240, NOW-100))
        self.assertEqual((result["backup_due"], result["binlog_due"]), (NOW+660, NOW+660))

    def test_no_rehearsals_or_linked_folders(self):
        self.add(parent=self.root / "idle-trials")
        self.add(parent=self.root / ".returned-mock")
        self.add(prefix="restore")
        self.tree[self.add()]["symlink"] = True
        status, report = self.run_cli()
        self.assertEqual(status, 1)
        self.assertEqual(report["alerts"], ["BACKUP_MISSING", "BINLOG_MISSING"])
        self.read_tail.assert_not_called()

    def test_ambiguous_snapshot_is_ineligible(self):
        self.add()
        self.add()
        self.assertEqual(self.run_cli()[0], 1)
        self.read_tail.assert_not_called()

    def test_unverified_or_bad_mtime(self):
        for change in (dict(parts=None), dict(mtime=NOW+1), dict(mtime=NOW-901)):
            with self.subTest(change=change):
                self.tree.clear()
                self.tree[self.add()].update(change)
                self.assertEqual(self.run_cli()[0], 1)
        self.read_tail.assert_not_called()

    def test_missing_or_damaged_tail(self):
        path = self.add(age=None)
        for tails in ({}, {NOW-100: b""}):
            with self.subTest(tails=tails):
                self.tree[path]["tails"] = tails
                status, result = self.run_cli()
                self.assertEqual((status, result["alerts"]), (1, ["BINLOG_MISSING"]))
                self.assertEqual((result["backup_due"], result["binlog_due"]), (NOW+700, 0))

    def test_pin_survives_new_generation_and_new_tail(self):
        path = self.add()
        args = self.pin()
        self.tree[path]["tails"][NOW-10] = b"second journal"
        self.add(seconds=50, age=20)
        self.assertEqual(self.run_cli()[1]["snapshot"], NOW-50)
        code, result = self.run_cli(*args)
        self.assertEqual(code, 0)
        self.assertEqual((result["snapshot"], result["cutoff"], result["pair_sha256"]), (NOW-200, NOW-100, args[-1]))
        self.assertEqual(result["remaining_s"], 700)

    def test_pin_does_not_fall_back_after_removal(self):
        path = self.add()
        args = self.pin()
        self.add(seconds=50, age=20)
        del self.tree[path]
        self.assertEqual(self.run_cli(*args)[0], 1)
        self.assertEqual(self.run_cli()[0], 0)

    def test_pin_binds_every_part_and_the_exact_tail(self):
        path = self.add()
        args = self.pin()
        item = self.tree[path]
        for container, key in [(item["parts"], k) for k in archive.BACKUP_PARTS] + [(item["tails"], NOW-100)]:
            with self.subTest(key=key), patch.dict(container, {key: b"other valid contents"}):
                code, result = self.run_cli(*args)
                self.assertEqual((code, result["alerts"], result["binlog_due"]), (1, ["PROBE_FAILED"], 0))
        self.tree[path]["tails"] = {NOW-20: b"new"}
        self.assertEqual(self.run_cli(*args)[0], 1)

    def test_owner_or_profile_mismatch(self):
        self.add()
        for change in (dict(restricted=False), dict(project="other"), dict(kind="other"), dict(stage="provisioning")):
            with self.subTest(change=change), patch.dict(self.record, change):
                self.assertEqual(self.run_cli()[0], 1)
        with patch.object(b01, "PORT", 1):
            self.assertEqual(self.run_cli()[0], 1)
        self.read_tail.assert_not_called()

    def test_owner_changes_at_final_read(self):
        self.add()

        def changed(*args):
            if self.read_tail.call_count == 2:
                self.record["token"] = "e" * 64
            return self.tail(*args)

        self.read_tail.side_effect = changed
        self.assertEqual(self.run_cli()[0], 1)
        self.assertEqual(self.read_tail.call_count, 2)

    def test_freshness_checked_again_after_read(self):
        self.add(seconds=899)

        def expires(*args):
            if self.read_tail.call_count == 2:
                self.now = NOW + 1
            return self.tail(*args)

        self.read_tail.side_effect = expires
        code, result = self.run_cli()
        self.assertEqual((code, result["remaining_s"], result["binlog_due"]), (1, 0, 0))

    def test_reserve_covers_complete_window_and_publication(self):
        self.add(seconds=480)
        for shift, reserve, required, expected in ((0, 0, 420, 0), (59, 0, 361, 0), (60, 0, 420, 1), (0, 60, 480, 1)):
            with self.subTest(shift=shift, reserve=reserve):
                self.now = NOW + shift
                code, result = self.run_cli("--for-window", "--warmup-seconds", str(reserve))
                self.assertTrue(result["current"])
                self.assertEqual((code, result["window_required_s"]), (expected, required))

    def test_monitoring_expires_both_inputs_at_the_base_deadline(self):
        monitor = runpy.run_path(str(HERE.parents[1] / "SAURES-CRM-frappe/gates/monitoring.py"))
        self.add(seconds=480)
        _, pair = self.run_cli("--for-window")
        inputs = dict(live=True, db=True, queue=True, optional=True, outbox_seconds=0,
                      backup_due=pair["backup_due"], binlog_due=pair["binlog_due"],
                      tls_expires=NOW + 30*86400, operation="read")
        samples = [monitor["Minute"](NOW + end, 2, 0, 100) for end in range(120, 421, 60)]
        assess = monitor["evaluate"]
        self.assertEqual(assess(now=NOW+419, minutes=samples[:5], **inputs)["alerts"], [])
        with self.assertRaises(ValueError):
            assess(now=NOW+420, minutes=samples[:5], **inputs)
        self.assertEqual(assess(now=NOW+420, minutes=samples[1:], **inputs)["alerts"],
                         ["BACKUP_MISSING", "BINLOG_MISSING"])

    def test_pin_cannot_follow_a_renamed_archive_or_another_owner(self):
        path = self.add()
        args = self.pin()
        with patch.dict(self.record, token="e" * 64):
            self.assertEqual(self.run_cli(*args)[0], 1)
        self.tree[self.root / "backup-0123456789"] = self.tree.pop(path)
        self.assertEqual(self.run_cli(*args)[0], 1)

    def test_one_second_short_is_current_only(self):
        self.add(seconds=481)
        self.assertEqual(self.run_cli()[0], 0)
        code, result = self.run_cli("--for-window")
        self.assertEqual((code, result["window_ready"], result["remaining_s"]), (1, False, 419))

    def test_invalid_selector_or_reserve(self):
        self.add()
        for args in (("--snapshot", str(NOW-200)), ("--pair-sha256", "d" * 64), ("--warmup-seconds", "-1")):
            with self.subTest(args=args):
                self.assertEqual(self.run_cli(*args)[0], 1)
        self.read_tail.assert_not_called()


if __name__ == "__main__":
    unittest.main()
