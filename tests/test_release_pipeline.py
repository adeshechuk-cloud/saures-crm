"""Portable checks of the release tooling. They do not execute hosted CI."""
from pathlib import Path
import unittest
from unittest.mock import patch
import os
import tempfile
from browser_runtime import chromium_options

ROOT=Path(__file__).resolve().parents[1]
class ReleasePipeline(unittest.TestCase):
    def test_explicit_browser_and_invalid_path(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'chromium.exe';p.touch()
            with patch.dict(os.environ,{'CHROMIUM_BIN':str(p)}),patch('browser_runtime.shutil.which',return_value=None):
                self.assertEqual(chromium_options(),{'executable_path':str(p)})
            with patch.dict(os.environ,{'CHROMIUM_BIN':str(p)+'-missing'}),patch('browser_runtime.shutil.which',return_value=None):
                with self.assertRaises(RuntimeError):chromium_options()
    def test_packaged_browser_fallback(self):
        with patch.dict(os.environ,{'CHROMIUM_BIN':''}),patch('browser_runtime.shutil.which',return_value=None):
            self.assertEqual(chromium_options(),{})
        with patch.dict(os.environ,{'CHROMIUM_BIN':''}),patch('browser_runtime.shutil.which',return_value='/usr/bin/chromium'):
            self.assertEqual(chromium_options(),{'executable_path':'/usr/bin/chromium'})
    def test_workflow_inventory_and_no_auto_publication(self):
        w=(ROOT/'.github/workflows/release-validation.yml').read_text(encoding='utf-8')
        for f in ('target-core-pilot.yml','pilot-backup-restore.yml'):
            self.assertIn('./.github/workflows/'+f,w)
            self.assertIn('  workflow_call:',(ROOT/'.github/workflows'/f).read_text(encoding='utf-8'))
        for f in ('windows-desktop.yml','tauri-pilot-windows.yml'):
            self.assertNotIn('./.github/workflows/'+f,w)
            self.assertFalse((ROOT/'.github/workflows'/f).exists())
            self.assertTrue((ROOT/'docs/archive/workflows'/f).is_file())
        self.assertIn("'baseline_gate_passed':False",w)
        self.assertIn("'production_release':False",w)
        self.assertNotIn('contents: write',w)
        b=(ROOT/'BUILD-WINDOWS.ps1').read_text(encoding='utf-8')
        self.assertIn('-r requirements-test-local.txt',b)
        self.assertIn('-m playwright install chromium',b)
if __name__=='__main__':unittest.main(verbosity=2)
