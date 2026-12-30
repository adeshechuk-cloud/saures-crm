"""Synthetic B01 metadata and sealed-file stand-ins. No service, vault or real archives."""
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "SAURES-CRM-frappe" / "infra"))
script = runpy.run_path(str(HERE / "e1-b01-export.py"))
export, local, archive = (script[k] for k in ("export", "local", "archive"))
fixtures = runpy.run_path(str(HERE / "test_b01_archive.py"))
IMAGE, PROJECT = "sha256:" + "1"*64, "saures-frappe-123456abcdef"
START, END = 1700000000, 1700000060


class Export(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        infra = root / "infra"
        self.enterContext(patch.object(Path, "cwd", return_value=root))
        self.enterContext(patch.multiple(local, INFRA=infra, STATE=infra / "state"))
        self.output = root / "bundle.zip"
        self.folder = local.STATE / ("b01-" + IMAGE[7:19])
        self.source = self.folder / "backup-0123456789"
        self.source.mkdir(parents=True)
        self.owner = dict(kind="b01", stage="ready", restricted=True, token="a"*64, image_id=IMAGE, project=PROJECT)
        (self.folder / "owner.json").write_text(json.dumps(self.owner))
        self.blobs = {"capture.bin": struct.pack(">QQ", START, START)}
        self.parts = fixtures["fixture"]()
        self.parts["binlog"] = gzip.compress(b"-- B01 cutoff b01-bin.000012 800 0-11-99\n" + fixtures["tail"]())
        for part in self.parts:
            name = f"binlog-{END}" if part == "binlog" else part
            self.blobs[name+".sfrappe"] = local.MAGIC + part.encode()
        for name, blob in self.blobs.items():
            (self.source / name).write_bytes(blob)
        for extra in ("owner.json", "site_config.json", "key", "binlog-1700000059.sfrappe"):
            (self.source / extra).write_bytes(b"never-export")
        self.key = self.enterContext(patch.object(archive, "read_key", return_value="mock"))
        self.enterContext(patch.object(local, "unseal", side_effect=self.unseal))

    def unseal(self, data, key, meta):
        self.assertEqual(data, local.MAGIC + meta["part"].encode())
        self.assertEqual((meta["archive"], meta["snapshot"]), (self.source.name, START))
        if meta["part"] == "binlog":
            self.assertEqual(meta["cutoff"], END)
        return self.parts[meta["part"]]

    def test_exact_members_and_reauthentication(self):
        result = export(IMAGE, PROJECT, START, END, self.output)
        self.assertTrue(result["authenticated"])
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o600)
        raw = self.output.read_bytes()
        self.assertEqual(result["sha256"], sha256(raw).hexdigest())
        self.assertNotIn(b"never-export", raw)
        self.assertNotIn(self.owner["token"].encode(), raw)
        expected = {self.source.name+"/"+name: blob for name, blob in self.blobs.items()}
        with ZipFile(self.output) as bundle:
            self.assertCountEqual(bundle.namelist(), expected)
            self.assertEqual({name: bundle.read(name) for name in expected}, expected)
            self.assertEqual(json.loads(bundle.comment), {k: sha256(v).hexdigest() for k,v in expected.items()})
            self.assertEqual(json.loads(bundle.comment), result["files_sha256"])
        paths = [call.args[0] for call in self.key.call_args_list]
        self.assertEqual(paths[:2], [self.source]*2)
        self.assertEqual(paths[2:], [paths[2]]*2)
        self.assertEqual(paths[2].parent.parent, local.STATE)
        self.assertFalse(paths[2].exists())

    def test_sealed_bundle_hides_metadata(self):
        output = self.output.with_suffix(".sfrappe")
        outer = local.unseal.side_effect
        def unseal(data, phrase, meta):
            if meta["part"] == "bundle":
                self.assertEqual(meta, dict(app_id=IMAGE, app_tag=IMAGE, part="bundle", archive=self.source.name))
                return self.payload
            return outer(data, phrase, meta)
        def seal(data, phrase, meta):
            self.assertTrue(data.startswith(b"PK"))
            self.payload = data
            return local.MAGIC + b"encrypted"
        local.unseal.side_effect = unseal
        with patch.object(local, "seal", side_effect=seal):
            result = export(IMAGE, PROJECT, START, END, output)
        self.assertTrue(result["authenticated"] and result["sealed"])
        self.assertEqual(output.read_bytes(), local.MAGIC + b"encrypted")
        self.assertEqual(result["sha256"], sha256(output.read_bytes()).hexdigest())

    def test_wrong_project_owner_or_interval(self):
        for project, start, end in (("saures-frappe-000000000000", START, END),
                                    (PROJECT, START+1, END), (PROJECT, START, END+1)):
            with self.subTest(project=project, start=start, end=end), self.assertRaises(ValueError):
                export(IMAGE, project, start, end, self.output)
        (self.folder / "owner.json").write_text(json.dumps(self.owner | dict(token="b"*64)))
        with self.assertRaises(ValueError):
            export(IMAGE, PROJECT, START, END, self.output)
        self.assertFalse(self.output.exists())

    def test_no_overwrite(self):
        self.output.write_bytes(b"original")
        with self.assertRaises(FileExistsError):
            export(IMAGE, PROJECT, START, END, self.output)
        self.assertEqual(self.output.read_bytes(), b"original")
        self.key.assert_not_called()

    def test_concurrent_creator_keeps_its_file(self):
        link = os.link

        def concurrent(source, output):
            output.write_bytes(b"other")
            link(source, output)

        with patch.object(os, "link", concurrent), self.assertRaises(FileExistsError):
            export(IMAGE, PROJECT, START, END, self.output)
        self.assertEqual(self.output.read_bytes(), b"other")

    def test_wrong_profile_never_opens_archive(self):
        for change in (dict(stage="provisioning"), dict(kind="rehearsal"), dict(restricted=False),
                       dict(image_id="sha256:" + "2"*64), dict(token=None)):
            (self.folder / "owner.json").write_text(json.dumps(self.owner | change))
            with self.subTest(change=change), self.assertRaises(ValueError):
                export(IMAGE, PROJECT, START, END, self.output)
        self.key.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_failed_zip_or_copy_verification_does_not_publish(self):
        with patch.object(ZipFile, "read", return_value=b"changed"), self.assertRaises(ValueError):
            export(IMAGE, PROJECT, START, END, self.output)
        self.assertFalse(self.output.exists())
        self.key.side_effect = ["mock", "mock", "mock", ValueError("unverified journal")]
        with self.assertRaisesRegex(ValueError, "unverified journal"):
            export(IMAGE, PROJECT, START, END, self.output)
        self.assertFalse(self.output.exists())
        self.assertFalse(list(local.STATE.glob(".export-*")))


if __name__ == "__main__":
    unittest.main()
