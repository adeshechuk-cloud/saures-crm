"""Fault injection on copies of public evidence only. No checkout changes."""
import unittest
from unittest.mock import patch

import verify_e0_3efca22 as check


class ArchiveTests(unittest.TestCase):
    def test_integrity_is_not_authorization(self):
        result = check.verify()
        self.assertTrue(result["integrity_verified"])
        self.assertEqual(result["signer_authority"], "UNCONFIRMED")
        self.assertFalse(result["promotion_allowed"] or result["import_allowed"])

    def test_tag_substitution(self):
        original = check.resolve
        for tag in ("audit/e0-key-124a096", "audit/e0-3efca22-52346276167"):
            def changed(ref):
                return "0" * 40 if ref == "refs/tags/" + tag else original(ref)
            with self.subTest(tag=tag), patch.object(check, "resolve", changed):
                with self.assertRaisesRegex(ValueError, "Changed .* tag"):
                    check.verify()

    def test_file_substitution(self):
        original = check.blob
        for target, reason in [
            ("reviewer.pub", "public key"), ("review.md", "SSH signature"),
            ("review.md.sig", "SSH signature"), ("frappe-offline.zip", "archive"),
            ("blockers.json", "Blocker list"), ("SAURES-CRM-frappe/gates/check.py", "Control mismatch"),
        ]:
            def changed(commit, name):
                data = original(commit, name)
                return b"X" + data[1:] if name == target else data
            with self.subTest(target=target), patch.object(check, "blob", changed):
                with self.assertRaisesRegex(ValueError, reason):
                    check.verify()
