"""Run with PYTHONPATH=SAURES-CRM-frappe/infra from the repository root."""
import os
import struct
import time
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import b01_archive as archive
import local


class ArchiveTest(unittest.TestCase):
    def test_complete_generation_only(self):
        with TemporaryDirectory(dir=local.INFRA, prefix=".test-b01-") as tmp, patch.object(Path, "home", return_value=Path(tmp)):
            root = Path(tmp) / "synthetic"
            folder = root / "restore-0123456789"
            folder.mkdir(parents=True)
            lock = dict(app_id="image", app_tag="image")
            parts = {k: k.encode() for k in archive.PARTS}
            self.assertEqual(archive.deadlines(root, "image"), (0, 0))
            now = int(time.time())
            archive.write_parts(folder, lock, parts, now-30, now)
            self.assertEqual(archive.read_parts(folder, lock), (parts, now-30, now))
            self.assertEqual(archive.deadlines(root, "image"), (now+870, now+900))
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
