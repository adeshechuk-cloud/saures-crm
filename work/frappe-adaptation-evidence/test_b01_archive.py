"""Run with PYTHONPATH=SAURES-CRM-frappe/infra from the repository root."""
import gzip
import io
import json
import os
import struct
import tarfile
import time
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import b01_archive as archive
import local


DUMP = b"""-- CHANGE MASTER TO MASTER_LOG_FILE='b01-bin.000012', MASTER_LOG_POS=400;
-- SET GLOBAL gtid_slave_pos='0-11-98';
"""
REPLAY = b"""# server id 11 \tStart: binlog v 4
BINLOG 'header'
# at 400
# server id 11 \tGTID 0-11-99 ddl thread_id=1
/*M!100001 SET @@session.gtid_seq_no=99*//*!*/;
# server id 11 \tGTID 0-11-100 trans thread_id=1
/*M!100001 SET @@session.gtid_seq_no=100*//*!*/;
# server id 11 \tWrite_rows: table id 380 flags: STMT_END_F
BINLOG 'row1'
COMMIT/*!*/;
# server id 11 \tRotate to b01-bin.000013  pos: 4
# server id 11 \tStart: binlog v 4
BINLOG 'header'
# server id 11 \tGtid list [0-11-100]
# server id 11 \tGTID 0-11-101 trans thread_id=1
/*M!100001 SET @@session.gtid_seq_no=101*//*!*/;
# server id 11 \tWrite_rows: table id 380 flags: STMT_END_F
BINLOG 'row2'
COMMIT/*!*/;
# End of log file
"""


def fixture():
    """Small full-backup fixture shared by RES and OBS, no service or external key."""
    config = dict(saures_b01=1, saures_local_owner="a"*64, db_password="test",
                  db_name="saures_test_aaaaaaaaaaaa")
    payload = json.dumps(config).encode()
    files = io.BytesIO()
    with tarfile.open(fileobj=files, mode="w:gz") as tar:
        info = tarfile.TarInfo("saures-test.localhost/site_config.json")
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))
    dump = (DUMP + b"USE `saures_test_aaaaaaaaaaaa`;\nCREATE TABLE `tabUser` (\n  `name` varchar(140) NOT NULL\n);\n"
            b"-- Dump completed on 2026-12-30 00:00:00\n")
    return dict(files=files.getvalue(), dump=gzip.compress(dump), rdb=b"REDIS0011\xff"+b"0"*8)


def tail():
    # Synthetic mariadb-binlog output. Offsets follow one committed ROW transaction.
    def event(end, text):
        return b"#261229 20:46:50 server id 11  end_log_pos %d CRC32 0x1bffb380 \t%s\n" % (end, text)

    return (b"# at 4\n" + event(256, b"Start: binlog v 4, server v 11.8")
            + b"BINLOG 'header'/*!*/;\n# at 400\n" + event(442, b"GTID 0-11-99 trans thread_id=1")
            + b"/*M!100001 SET @@session.gtid_seq_no=99*//*!*/;\nSTART TRANSACTION\n/*!*/;\n"
            + b"# at 442\n# at 571\n" + event(571, b"Annotate_rows:")
            + event(620, b"Table_map: `test`.`table` mapped to number 1")
            + b"# at 620\n" + event(769, b"Update_rows: table id 1 flags: STMT_END_F")
            + b"BINLOG 'rows'/*!*/;\n# at 769\n" + event(800, b"Xid = 12")
            + b"COMMIT/*!*/;\n# End of log file\n")


def publish_tail(path, snapshot, cutoff, lock):
    parts, _, _ = archive.read_parts(path, lock)
    payload = gzip.compress(b"-- B01 cutoff b01-bin.000012 800 0-11-99\n" + tail())
    return archive.publish_tail(path, lock, parts, snapshot, cutoff, payload)


class ArchiveTest(unittest.TestCase):
    def test_binlog_chain(self):
        parts = dict(dump=gzip.compress(DUMP), binlog=gzip.compress(REPLAY))
        archive.verify_replay(parts)
        for old, new in ((b"# at 400", b"# at 401"), (b"000013", b"000014"),
                         (b"GTID 0-11-100", b"GTID 0-11-99"), (b"0-11-100]", b"0-11-101]"),
                         (b"seq_no=101", b"seq_no=102"), (b"COMMIT", b"ROLLBACK"),
                         (b"BINLOG 'row2'", b""), (b"# End of log file", b"")):
            with self.subTest(change=old), self.assertRaises(ValueError):
                archive.verify_replay(dict(parts, binlog=gzip.compress(REPLAY.replace(old, new))))
        for bad in (dict(parts, dump=parts["dump"][:-2]), dict(parts, binlog=b"broken"),
                    dict(parts, dump=gzip.compress(DUMP + DUMP))):
            with self.assertRaises(ValueError):
                archive.verify_replay(bad)
        with patch.object(local, "MAX_PAYLOAD", len(DUMP) - 1), self.assertRaises(ValueError):
            archive.verify_replay(parts)

    def test_latest_complete_capture_survives_copy_and_lost_key(self):
        with TemporaryDirectory(dir=local.INFRA, prefix=".test-b01-") as tmp, patch.object(Path, "home", return_value=Path(tmp)):
            root = Path(tmp) / "synthetic"
            old, new = root / "restore-0000000001", root / "restore-0000000002"
            lock = dict(app_id="image", app_tag="image")
            parts = dict(files=b"files", rdb=b"rdb", dump=gzip.compress(DUMP), binlog=gzip.compress(REPLAY))
            now = int(time.time())
            for folder, age in ((old, 600), (new, 120)):
                folder.mkdir(parents=True)
                archive.write_parts(folder, lock, parts, now-age, now-age+10)
            # Copying or touching an older directory must not move its recovery point.
            os.utime(new, (now-10, now-10))
            os.utime(old, (now, now))
            latest, previous = (now+780, now+790), (now+300, now+310)
            self.assertEqual(archive.deadlines(root, "image"), latest)
            key = archive.key_file(new)
            saved = key.with_suffix(".saved")
            key.rename(saved)
            self.assertEqual(archive.deadlines(root, "image"), previous)
            with key.open("xb") as out:
                out.write(archive.key_file(old).read_bytes())
            key.chmod(0o600)
            with self.assertRaises(local.Blocked):
                archive.read_parts(new, lock)
            self.assertEqual(archive.deadlines(root, "image"), previous)
            with patch.object(time, "time", return_value=now+301):
                self.assertEqual(archive.deadlines(root, "image"), (0, 0))
                saved.replace(key)
                self.assertEqual(archive.deadlines(root, "image"), latest)
                self.assertEqual(archive.read_parts(new, lock), (parts, now-120, now-110))

    def test_overlapping_rehearsals_keep_latest_usable_cutoff(self):
        with TemporaryDirectory(dir=local.INFRA, prefix=".test-b01-") as tmp, patch.object(Path, "home", return_value=Path(tmp)):
            root = Path(tmp) / "synthetic"
            lock = dict(app_id="image", app_tag="image")
            parts = dict(fixture(), binlog=gzip.compress(REPLAY))
            now = int(time.time())
            older, newer = root / "restore-0000000001", root / "restore-0000000002"
            for path, start, end in ((older, now-240, now-10), (newer, now-120, now-90)):
                path.mkdir(parents=True)
                archive.write_parts(path, lock, parts, start, end)
            self.assertEqual(archive.deadlines(root, "image"), (now+780, now+890))
            # Expiring the older base also retires its later cutoff.
            with patch.object(time, "time", return_value=now+660):
                self.assertEqual(archive.deadlines(root, "image"), (now+780, now+810))

    def test_snapshot_ignores_broken_neighbours_and_rejects_ambiguity(self):
        with TemporaryDirectory(dir=local.INFRA, prefix=".test-b01-") as tmp, patch.object(Path, "home", return_value=Path(tmp)):
            root = Path(tmp) / "synthetic"
            first, second, broken = (root / ("restore-%010d" % i) for i in range(3))
            for path in (first, second, broken):
                path.mkdir(parents=True)
            (broken / "capture.bin").write_bytes(b"short")
            lock = dict(app_id="image", app_tag="image")
            parts = dict(files=b"files", rdb=b"rdb", dump=gzip.compress(DUMP), binlog=gzip.compress(REPLAY))
            now = int(time.time())
            with self.assertRaisesRegex(ValueError, "No valid"):
                archive.read_snapshot(root, "image", now)
            archive.write_parts(first, lock, parts, now, now)
            (root / "restore-1111111111").symlink_to(first, target_is_directory=True)
            self.assertEqual(archive.read_snapshot(root, "image", now), (first, parts, now, now))
            archive.write_parts(second, lock, parts, now, now)
            with self.assertRaisesRegex(ValueError, "Ambiguous"):
                archive.read_snapshot(root, "image", now)
            (first / "dump.sfrappe").unlink()
            self.assertEqual(archive.read_snapshot(root, "image", now), (second, parts, now, now))

    def test_complete_generation_only(self):
        with TemporaryDirectory(dir=local.INFRA, prefix=".test-b01-") as tmp, patch.object(Path, "home", return_value=Path(tmp)):
            root = Path(tmp) / "synthetic"
            folder = root / "restore-0123456789"
            folder.mkdir(parents=True)
            lock = dict(app_id="image", app_tag="image")
            parts = dict(files=b"files", rdb=b"rdb", dump=gzip.compress(DUMP), binlog=gzip.compress(REPLAY))
            self.assertEqual(archive.deadlines(root, "image"), (0, 0))
            now = int(time.time())
            with self.assertRaises(ValueError):
                archive.write_parts(folder, lock, dict(parts, binlog=b"invalid"), now-30, now)
            self.assertEqual(list(folder.iterdir()), [])
            archive.write_parts(folder, lock, parts, now-30, now)
            self.assertEqual(archive.read_parts(folder, lock), (parts, now-30, now))
            self.assertEqual(archive.deadlines(root, "image"), (now+870, now+900))
            # An intact encrypted payload can still contain a logically incomplete replay.
            binlog = folder / "binlog.sfrappe"
            original = binlog.read_bytes()
            meta = dict(lock, part="binlog", archive=folder.name, snapshot=now-30, cutoff=now)
            gap = gzip.compress(REPLAY.replace(b"000013", b"000014"))
            binlog.write_bytes(local.seal(gap, archive.key_file(folder).read_text(), meta))
            with self.assertRaisesRegex(ValueError, "rotation"):
                archive.read_parts(folder, lock)
            self.assertEqual(archive.deadlines(root, "image"), (0, 0))
            binlog.write_bytes(original)
            with patch.object(time, "time", return_value=now+875):
                for part in folder.glob("*.sfrappe"):
                    os.utime(part, (now+875, now+875))
                self.assertEqual(archive.deadlines(root, "image"), (0, 0))
                for part in folder.glob("*.sfrappe"):
                    os.utime(part, (now, now))
            capture = folder / "capture.bin"
            capture.write_bytes(struct.pack(">QQ", now, now))
            self.assertEqual(archive.deadlines(root, "image"), (0, 0))
            capture.write_bytes(struct.pack(">QQ", now-30, now))
            self.assertTrue(all(archive.deadlines(root, "image")))
            self.assertEqual(archive.deadlines(root, "other"), (0, 0))
            other = root / "restore-abcdef0123"
            other.mkdir()
            archive.write_parts(other, lock, parts, now-30, now)
            a, b = folder / "rdb.sfrappe", other / "rdb.sfrappe"
            one, two = a.read_bytes(), b.read_bytes()
            a.write_bytes(two)
            b.write_bytes(one)
            self.assertEqual(archive.deadlines(root, "image"), (0, 0))
            a.write_bytes(one)
            self.assertEqual(archive.deadlines(root, "image"), (now+870, now+900))
            capture.unlink()
            self.assertEqual(archive.deadlines(root, "image"), (0, 0))
            capture.write_bytes(struct.pack(">QQ", now-30, now))
            b.unlink()
            key = archive.key_file(folder)
            self.assertEqual(key.stat().st_mode & 0o777, 0o600)
            key.chmod(0o644)
            self.assertEqual(archive.deadlines(root, "image"), (0, 0))
            key.chmod(0o600)
            file = folder / "dump.sfrappe"
            raw = file.read_bytes()
            file.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
            self.assertEqual(archive.deadlines(root, "image"), (0, 0))
            file.write_bytes(raw)
            os.utime(file, (1, 1))
            self.assertEqual(archive.deadlines(root, "image"), (0, 0))
            file.unlink()
            self.assertEqual(archive.deadlines(root, "image"), (0, 0))


if __name__ == "__main__":
    unittest.main()
