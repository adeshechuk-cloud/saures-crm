"""Offline contract checks for the Bitrix order identity/revision policy."""
import unittest

from saures_crm.bitrix_order_policy import normalize_order, decide_revision


class OrderPolicyTests(unittest.TestCase):
    def test_identity(self):
        row = normalize_order({"ID": "123", "ACCOUNT_NUMBER": "A-123",
                               "DATE_UPDATE": "2026-12-31T10:00:00+03:00"})
        self.assertEqual(row["source_key"], "bitrix:123")
        self.assertEqual(row["order_number"], "A-123")

    def test_reject_invalid_ids(self):
        for value in ("0", "-1", "abc", None, True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_order({"ID": value, "DATE_UPDATE": "2026-12-31T10:00:00+03:00"})

    def test_missing_revision(self):
        with self.assertRaises(ValueError):
            normalize_order({"ID": 123})

    def test_older_and_equal_are_ignored(self):
        self.assertEqual(decide_revision("2026-12-31T11:00:00+03:00",
                                         "2026-12-31T10:00:00+03:00"), "ignore")
        self.assertEqual(decide_revision("2026-12-31T11:00:00+03:00",
                                         "2026-12-31T11:00:00+03:00"), "ignore")

    def test_timezone_comparison(self):
        self.assertEqual(decide_revision("2026-12-31T10:00:00+00:00",
                                         "2026-12-31T14:00:00+03:00"), "update")

    def test_reject_naive_timestamps(self):
        with self.assertRaises(ValueError):
            normalize_order({"ID": 123, "DATE_UPDATE": "2026-12-31 10:00:00"})
