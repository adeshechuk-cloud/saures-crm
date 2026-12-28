"""Fault injection on copies of public evidence only. No checkout changes."""
import unittest
from unittest.mock import patch

import verify_e0_3efca22 as check


class ArchiveTests(unittest.TestCase):
    def test_integrity_is_not_authorization(self):
        result = check.verify()
        self.assertTrue(result["integrity_verified"])
        self.assertEqual(result["signer_authority"], "TECHNICAL_REPLAY_ONLY")
        self.assertEqual(result["archive_substitution"], "PRIVATE_GIT_REPRODUCTION_ONLY")
        self.assertEqual(result["review"], "REVIEW_PENDING")
        self.assertFalse(result["owner_signature_verified"])
        self.assertFalse(result["promotion_allowed"] or result["import_allowed"])

    def test_changed_transcript(self):
        with patch.object(check.Path, "read_bytes", return_value=b"{}"):
            with self.assertRaisesRegex(ValueError, "Decision copy"):
                check.verify()

    def test_no_transfer_or_promotion(self):
        decision = check.decision_copy()
        for field, value in [("revision", "0"*40), ("scope", "G-E1"), ("transferable", 0),
                             ("review", "REVIEW_PASS"), ("promotion_allowed", True),
                             ("import_allowed", True), ("manifest_sha256", "0"*64)]:
            with self.subTest(field=field), patch.object(check, "decision_copy", return_value={**decision, field:value}):
                with self.assertRaisesRegex(ValueError, "Decision scope"):
                    check.verify()

    def test_tag_substitution(self):
        original = check.resolve
        for tag in ("audit/e0-decision-3efca22", "audit/e0-key-124a096", "audit/e0-3efca22-52346276167"):
            def changed(ref):
                return "0" * 40 if ref == "refs/tags/" + tag else original(ref)
            with self.subTest(tag=tag), patch.object(check, "resolve", changed):
                with self.assertRaisesRegex(ValueError, "Changed .* tag"):
                    check.verify()

    def test_file_substitution(self):
        original = check.blob
        for target, reason in [
            ("github-run.json", "run record"), ("reviewer.pub", "public key"), ("review.md", "SSH signature"),
            ("review.md.sig", "SSH signature"), ("frappe-offline.zip", "archive"),
            ("blockers.json", "Blocker list"), ("SAURES-CRM-frappe/gates/check.py", "Control mismatch"),
        ]:
            def changed(commit, name):
                data = original(commit, name)
                return b"X" + data[1:] if name == target else data
            with self.subTest(target=target), patch.object(check, "blob", changed):
                with self.assertRaisesRegex(ValueError, reason):
                    check.verify()
