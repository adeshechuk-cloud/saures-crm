"""Offline policy tests: run with python -m unittest tests.test_bitrix_customer_match."""
import unittest
from saures_crm.bitrix_customer_match import match_customer, normalize_inn, normalize_phone


class MatchTests(unittest.TestCase):
    def test_inn_priority(self):
        candidates = [{"name":"A","kind":"Организация","inn":"7701234567","phone":"+79990000000"},
                      {"name":"B","kind":"Организация","inn":"7801234567","phone":"+79990000000"}]
        self.assertEqual(match_customer({"kind":"Организация","inn":"7701234567","phone":"+79990000000"},candidates),("match","A"))

    def test_different_inn_never_matches_by_shared_phone(self):
        candidates = [{"name":"A","kind":"Организация","inn":"7701234567","phone":"+79990000000"}]
        self.assertEqual(match_customer({"kind":"Организация","inn":"7801234567",
                                         "phone":"+79990000000"},candidates),("review",None))

    def test_different_inn_never_matches_by_shared_email(self):
        candidates = [{"name":"A","kind":"ИП","inn":"770123456789","email":"shared@example.org"}]
        self.assertEqual(match_customer({"kind":"ИП","inn":"780123456789",
                                         "email":"shared@example.org"},candidates),("review",None))

    def test_ambiguous_inn(self):
        candidates = [{"name":"A","kind":"Организация","inn":"7701234567"},
                      {"name":"B","kind":"Организация","inn":"7701234567"}]
        self.assertEqual(match_customer({"kind":"Организация","inn":"7701234567"},candidates),("review",None))

    def test_contact_conflict(self):
        candidates = [{"name":"A","kind":"Физлицо","phone":"+7 (999) 000-00-00"},
                      {"name":"B","kind":"Физлицо","email":"USER@EXAMPLE.ORG"}]
        self.assertEqual(match_customer({"kind":"Физлицо","phone":"89990000000","email":"user@example.org"},candidates),("review",None))

    def test_email(self):
        self.assertEqual(match_customer({"kind":"Физлицо","email":" U@Example.org "},
                         [{"name":"X","kind":"Физлицо","email":"u@example.org"}]),("match","X"))

    def test_no_match(self):
        self.assertEqual(match_customer({"kind":"Физлицо","phone":"+79990000000"},[]),("new",None))

    def test_kind_isolation(self):
        self.assertEqual(match_customer({"kind":"Физлицо","phone":"+79990000000"},
                         [{"name":"O","kind":"Организация","phone":"+79990000000"}]),("new",None))

    def test_invalid_email(self):
        with self.assertRaises(ValueError):
            match_customer({"kind":"Физлицо","email":"not-email"},[])

    def test_normalization(self):
        self.assertEqual(normalize_phone("8 (999) 000-00-00"),"+79990000000")
        self.assertEqual(normalize_inn(" 7701234567 "),"7701234567")
