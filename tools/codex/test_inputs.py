"""Offline checks for the Frappe compilation caches."""
import importlib.util
import io
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


debs = load("fetch-debs")
inputs = load("prepare-inputs")


class InputTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.digest = sha256(b"sample").hexdigest()

    def test_bad_checksum_not_installed(self):
        target = self.root / "sample.deb"
        with self.assertRaises(ValueError):
            debs.install_candidate(io.BytesIO(b"other"), target, self.digest)
        self.assertFalse(target.exists())

    def test_existing_cache_not_replaced(self):
        target = self.root / "sample.deb"
        target.write_bytes(b"old")
        with self.assertRaises(ValueError):
            debs.install_candidate(io.BytesIO(b"sample"), target, self.digest)
        self.assertEqual(target.read_bytes(), b"old")

    def test_symlink_refused(self):
        (self.root / "link").symlink_to(self.root)
        with self.assertRaises(ValueError):
            debs.regular_path(self.root / "link" / "sample.deb")

    def test_locked_package_counts(self):
        self.assertEqual({group: len(debs.read_lock(group)) for group in debs.GROUPS},
                         {"os-patches": 9, "xml-patches": 1, "util-patches": 8, "expat-patches": 1})

    def test_cache_rechecked_before_staging(self):
        lock = self.root / "inputs.sha256"
        (self.root / "parts").mkdir()
        (self.root / "parts/test.deb").write_bytes(b"wrong")
        with patch.dict(inputs.LOCKS, {"sample": lock}):
            for name in ("../outside", "tools/test.deb"):
                lock.write_text(f"{self.digest}  {name}\n")
                with self.assertRaises(ValueError):
                    inputs.stage(self.root, ["sample"])
        self.assertFalse((self.root / "sample").exists())
