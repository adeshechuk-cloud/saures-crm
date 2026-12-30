"""Synthetic returned packages only. The key lookup, envelope and restore are mocked."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import runpy
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "SAURES-CRM-frappe" / "infra"))
script = runpy.run_path(str(HERE / "e1-b01-offsite.py"))
extract, rehearse, local = (script[k] for k in ("extract", "rehearse", "local"))
NAME, BASE, END = "backup-0123456789", 1700000000, 1700000060
PARTS = [("capture.bin", struct.pack(">QQ", BASE, BASE)),
         *((p+".sfrappe", local.MAGIC + p.encode()) for p in ("files", "rdb", "dump", f"binlog-{END}"))]


def package(parts=PARTS, *, wrong_sum=False):
    stream = BytesIO()
    sums = {}
    with ZipFile(stream, "w") as bundle:
        for name, data in parts:
            member = NAME + "/" + name
            bundle.writestr(member, data)
            sums[member] = sha256(data).hexdigest()
        if wrong_sum:
            sums[NAME + "/capture.bin"] = "0"*64
        bundle.comment = json.dumps(sums, sort_keys=True).encode()
    return stream, dict(archive=NAME, snapshot=BASE, cutoff=END, files_sha256=sums)


class Returned(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.target = self.root / NAME
        self.target.mkdir()

    def test_exact_five_parts(self):
        stream, receipt = package()
        extract(stream, self.target, receipt)
        self.assertEqual({f.name: f.read_bytes() for f in self.target.iterdir()}, dict(PARTS))

    def test_bad_receipt_or_wrong_matching_checksums(self):
        stream, receipt = package()
        receipt["files_sha256"][NAME + "/capture.bin"] = "0"*64
        with self.assertRaisesRegex(ValueError, "Unexpected bundle members"):
            extract(stream, self.target, receipt)
        stream, receipt = package(wrong_sum=True)
        with self.assertRaisesRegex(ValueError, "Changed part"):
            extract(stream, self.target, receipt)

    def test_missing_reordered_extra_or_wrong_journal(self):
        for parts in (PARTS[:-1], PARTS[::-1], PARTS + [("extra.bin", b"extra")],
                      PARTS[:-1] + [(f"binlog-{END+1}.sfrappe", PARTS[-1][1])]):
            stream, receipt = package(parts)
            with self.subTest(names=[name for name, _ in parts]), self.assertRaises(ValueError):
                extract(stream, self.target, receipt)
            self.assertFalse(any(self.target.iterdir()))

    def test_invalid_part_format_even_with_matching_sums(self):
        for index in (0, 1):
            parts = PARTS.copy()
            parts[index] = (parts[index][0], b"wrong")
            stream, receipt = package(parts)
            with self.subTest(index=index), self.assertRaisesRegex(ValueError, "Changed part"):
                extract(stream, self.target, receipt)

    def test_refuses_overwrite(self):
        existing = self.target / "files.sfrappe"
        existing.write_bytes(b"original")
        stream, receipt = package()
        with self.assertRaises(FileExistsError):
            extract(stream, self.target, receipt)
        self.assertEqual(existing.read_bytes(), b"original")

    def test_incomplete_history_stops_before_restore(self):
        stream, report = package()
        infra = self.root / "infra"
        state = infra / "state"
        state.mkdir(parents=True)
        bundle, receipt = infra / "returned", infra / "receipt"
        payload = b"synthetic"
        bundle.write_bytes(payload)
        digest = sha256(payload).hexdigest()
        receipt.write_text(json.dumps(dict(report, bytes=len(payload), sha256=digest, sealed=True, authenticated=True)))
        restore = Mock(side_effect=AssertionError("Unexpected restore"))
        self.enterContext(patch.object(Path, "cwd", return_value=self.root))
        self.enterContext(patch.multiple(local, INFRA=infra, STATE=state, unseal=Mock(return_value=stream.getvalue())))
        self.enterContext(patch.object(script["archive"], "read_key", return_value=None))
        self.enterContext(patch.dict(script["replay"], restore=restore))
        self.enterContext(patch.dict(rehearse.__globals__, HERE=self.root))
        for groups, last in ((23, "finished"), (24, "stopped")):
            events = [dict(event="verified_backup", snapshot=BASE, cutoff=END), dict(event="journal_applied"),
                      dict(event="compared", groups=groups), dict(event=last)]
            history = {"backup": {"restore": {"events": events}}}
            (self.root / "e1-b01-closure-20261230.json").write_text(json.dumps(history))
            with self.subTest(groups=groups, last=last), self.assertRaisesRegex(ValueError, "Incomplete historical"):
                rehearse("sha256:" + "1"*64, "saures-frappe-123456abcdef", bundle, receipt, digest)
            self.assertFalse(any(state.iterdir()))
        restore.assert_not_called()


if __name__ == "__main__":
    unittest.main()
