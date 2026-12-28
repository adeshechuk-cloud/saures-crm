"""Offline dealer imports, including partial snapshots and unchanged historical prices."""
import json
import unittest
from io import BytesIO

from saures_crm.catalog_import import planner as p
from saures_crm.catalog_import.parser import parse_catalog, CatalogValidationError
from saures_crm.catalog_import.line_policy import check_price, TYPE
from saures_crm.catalog_import.tables import LABELS, HEADER


def dealer(prices, *, status="LISTED", mode="synthetic", labels=LABELS):
    data = dict(source_mode=mode, source_label="DEMO", effective_date="2026-01-01",
                proposed_columns=[dict(source_column=k, column_id=None, column_revision=None,
                                       currency="RUB", vat_mode="included", vat_rate="22") for k in labels],
                rows=[dict(sku="AA", name="DEMO-A", category="A", source_status=status, prices=prices)])
    return parse_catalog(json.dumps(data).encode(), "json")


class PriceMergeTest(unittest.TestCase):
    def setUp(self):
        self.initial = dealer([100, 90, 80, 70, 60, 50, 0])
        change = self.plan(self.initial, {})
        self.row = {**dict.fromkeys(p.FIELDS), **change.fields, "disabled": 0, p.PRICE_AT: "2026-01-02 01:00:00"}

    def plan(self, catalog, existing=None):
        if existing is None:
            existing = {self.row["product_code"]: self.row}
        return p.build_plan(catalog, existing, "manager", catalog.sha256).changes[0]

    def test_partial_and_replay(self):
        patch = dealer(["", 0, None, "73.12", None, None, None])
        c = self.plan(patch)
        self.assertNotIn("standard_rate", c.fields)
        for i in [0, 2, 4, 5, 6]:
            self.assertNotIn(p.RATES[i], c.fields)
        self.row.update(c.fields)
        self.assertEqual(self.row[p.MASK], "1111111")
        self.assertEqual([self.row[k] for k in p.RATES], ["100.00", "0.00", "80.00", "73.12", "60.00", "50.00", "0.00"])
        self.assertFalse(self.plan(patch).fields)
        other = self.plan(dealer([101] + [None] * 6))
        self.row.update(other.fields)
        self.assertEqual(self.row["standard_rate"], "101.00")
        for label, rate, digest in [("D", 0, self.initial.sha256), ("1", 0, patch.sha256),
                                    ("Розничная", 101, self.row[p.PRICE_HASH])]:
            line = {TYPE: label, "rate": rate, p.PRICE_HASH: digest}
            check_price(line, None, self.row, "RUB")
            with self.assertRaises(ValueError):
                check_price({**line, p.PRICE_HASH: "f"*64}, None, self.row, "RUB")
        self.assertFalse(self.plan(self.initial).fields[p.ORIGINS])

    def test_empty_and_discontinued(self):
        blank = dealer([None] * 7)
        self.assertFalse(self.plan(blank).fields)
        self.assertFalse(self.plan(blank).write_price)
        inactive = self.plan(dealer([None] * 7, status="DISCONTINUED"))
        self.assertEqual(inactive.fields, {p.DISCONTINUED: 1, "disabled": 1})
        self.assertFalse(inactive.write_price)
        new = self.plan(blank, {})
        self.assertTrue(new.fields["disabled"])
        self.assertFalse(new.write_price)
        self.assertNotIn(p.PRICE_HASH, new.fields)

    def test_six_columns_and_strict_mapping(self):
        c = dealer([99]*6, labels=LABELS[:-1])
        self.assertEqual(c.offers[0].prices[-1], None)
        self.assertNotIn(p.RATES[-1], self.plan(c).fields)
        self.assertEqual(self.plan(c, {}).fields[p.MASK], "1111110")
        with self.assertRaises(CatalogValidationError):
            dealer([99]*6, labels=LABELS[1:])
        self.assertTrue(dealer([99]*6).issues)
        self.assertTrue(dealer([99]*7, labels=LABELS[:-1]).issues)
        self.assertTrue(dealer([99]*5, labels=LABELS[:-1]).issues)

    def test_six_column_workbook(self):
        from openpyxl import Workbook
        wb = Workbook()
        wb.active.append(["SAURES", "2026-02-02", "RUB", "НДС включён 22%"])
        wb.active.append(HEADER[:-1])
        wb.active.append(["AA", "DEMO-A", "A", "LISTED", 105, None, 0, 55, 44, 33])
        stream = BytesIO()
        wb.save(stream)
        c = self.plan(parse_catalog(stream.getvalue(), "xlsx"))
        self.assertEqual(c.fields[p.MASK], "1111111")
        self.assertNotIn(p.RATES[-1], c.fields)
        self.assertNotIn(p.RATES[1], c.fields)
        self.assertEqual(c.fields[p.RATES[2]], "0.00")

    def test_unavailable_stays_unavailable_and_preview_is_read_only(self):
        self.row[p.MASK] = "1111110"
        c = self.plan(dealer([105] + [None]*6))
        self.assertEqual(c.fields[p.MASK], "1111110")
        data = dealer([105]*6, mode="real_preflight", labels=LABELS[:-1])
        existing = {self.row["product_code"]: self.row}
        self.assertFalse(p.build_plan(data, existing, "manager").changes[0].fields)
        with self.assertRaises(CatalogValidationError):
            self.plan(data)

    def test_untrusted_or_incompatible_previous_prices(self):
        for key, value in [(p.PRICE_HASH, ""), (p.PRICE_CURRENCY, "USD"), (p.MASK, "111"), (p.RATES[-1], None)]:
            with self.subTest(key=key), self.assertRaises(CatalogValidationError):
                self.plan(dealer([101]+[None]*6), {self.row["product_code"]: {**self.row, key: value}})

    def test_existing_nonzero_d_and_legacy_retail(self):
        full = self.plan(dealer([101, 81, 71, 61, 51, 41, "29.55"]))
        self.row.update(full.fields)
        c = self.plan(dealer([100]*6, labels=LABELS[:-1]))
        self.row.update(c.fields)
        self.assertEqual(self.row[p.RATES[6]], "29.55")
        self.assertEqual(p.price_origins(self.row)["6"]["sha256"], full.fields[p.PRICE_HASH])
        self.assertEqual(p.price_origins(self.row)["6"]["at"], "2026-01-02 01:00:00")
        self.row.update({p.MASK: "", p.ORIGINS: "", "standard_rate": "23.15", **dict.fromkeys(p.RATES)})
        legacy = self.plan(dealer([None, 42] + [None]*5))
        self.assertEqual(legacy.fields[p.MASK], "1100000")
        self.assertEqual(legacy.fields[p.RATES[0]], "23.15")
        self.assertNotIn("standard_rate", legacy.fields)

    def test_bad_origins_fail_closed(self):
        for raw in ("{", "[]", '{"6":{"sha256":"bad"}}'):
            self.row[p.ORIGINS] = raw
            with self.assertRaises(CatalogValidationError):
                self.plan(dealer([101]+[None]*6))
            with self.assertRaises(CatalogValidationError):
                check_price({TYPE: "D", "rate": 0, p.PRICE_HASH: self.initial.sha256}, None, self.row, "RUB")

    def test_preview_identifies_retained_retail_and_hides_missing_retail(self):
        patch = dealer([None, 42] + [None]*5)
        self.row.update(self.plan(patch).fields)
        preview = self.plan(patch).public()
        self.assertEqual(preview["current_rate"], "100")
        self.assertEqual(preview["current_price_snapshot"], self.initial.sha256)
        self.row.update({p.MASK: "0111111", "standard_rate": 0, p.ORIGINS: ""})
        preview = self.plan(patch).public()
        self.assertIsNone(preview["current_rate"])
        self.assertIsNone(preview["current_price_snapshot"])
