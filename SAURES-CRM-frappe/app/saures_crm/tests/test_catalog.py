import unittest
import json
from saures_crm.catalog_import.tables import LABELS, CSV_HEADER
from saures_crm.catalog_import.planner import MASK, RATES, DISCONTINUED
from saures_crm.catalog_import.line_policy import check_price, TYPE
from decimal import Decimal
from saures_crm.catalog_import.line_policy import index_previous_lines, unchanged_historical_line
from saures_crm.catalog_import.parser import parse_catalog, CatalogValidationError, XML_SOURCE, CSV_SOURCE, validate_category_hierarchy
from saures_crm.catalog_import.planner import build_plan, FIELDS, SOURCE_ID, SOURCE, PRICE_HASH, PRICE_CURRENCY, PRICE_ACTOR, PRICE_AT


def xml(offers=None):
    if offers is None:
        offers = '<offer id="201"><url>https://www.saures.ru/test</url><name>Test product</name><price>123.45</price><currencyId>RUR</currencyId><categoryId>2</categoryId><vendorCode>TEST-1</vendorCode><description><![CDATA[<p>Not imported</p>]]></description><param name="X">1</param></offer><offer id="202"><name>Missing vendor SKU</name><price>0</price><currencyId>RUR</currencyId><categoryId>1</categoryId></offer>'
    return ('<?xml version="1.0" encoding="utf-8"?><!DOCTYPE yml_catalog SYSTEM "shops.dtd"><yml_catalog date="2026-12-22T14:18:03+03:00"><shop><name>SAURES</name><company>SAURES</company><url>https://www.saures.ru</url><platform>BSM/Yandex/Market</platform><version>2.2.0</version><currencies><currency id="RUR" rate="1"/></currencies><categories><category id="1">Root</category><category id="2" parentId="1">Child</category></categories><offers>'+offers+'</offers></shop></yml_catalog>').encode()


def simulated_existing(plan):
    rows = {}
    for change in plan.changes:
        record = dict.fromkeys(FIELDS, None)
        record.update(name=change.offer.product_code, modified="2026-12-22 12:00:00", standard_rate=0)
        record.update(change.fields)
        if change.write_price:
            record[PRICE_AT] = "2026-12-22 12:00:00"
        rows[change.offer.product_code] = record
    return rows


class CatalogTest(unittest.TestCase):
    def test_seven_rates_and_immutable_snapshot(self):
        data = dict(source_mode="synthetic", source_label="DEMO", effective_date="2026-01-01",
                    proposed_columns=[dict(source_column=k, column_id=None, column_revision=None,
                                           currency="RUB", vat_mode="included", vat_rate="22") for k in LABELS],
                    rows=[dict(sku="AA", name="DEMO-A", category="A", source_status="DISCONTINUED",
                               prices=[None, "0", "20", "31.50", "42", "50", "60"])])
        c = parse_catalog(json.dumps(data).encode(), "json")
        p = build_plan(c, {}, "manager", c.sha256)
        row = p.changes[0].fields
        self.assertEqual(row[MASK], "0111111")
        self.assertEqual(row[DISCONTINUED], 1)
        self.assertIsNone(row[RATES[0]])
        self.assertEqual(row[RATES[1]], "0.00")
        line = {"product_code": row["product_code"], "rate": 0, TYPE: "1", PRICE_HASH: c.sha256}
        check_price(line, None, row, "RUB")
        with self.assertRaises(ValueError):
            check_price(dict(line, **{TYPE: LABELS[0]}), None, row, "RUB")
        changed = dict(row, **{PRICE_HASH: "a"*64, RATES[1]: "15"})
        check_price(line, line, changed, "RUB")
        with self.assertRaises(ValueError):
            check_price(line, None, changed, "RUB")
        self.assertFalse(build_plan(c, simulated_existing(p), "manager", c.sha256).changes[0].fields)

    def test_csv_duplicates_and_missing_sku(self):
        row = "DEMO-A;;;;;;A;;;;;;11.00000000;RUB"
        data = (CSV_HEADER + "\n" + row + "\n" + row + "\n" + row.replace(";A;", ";B;")).encode()
        c = parse_catalog(data, CSV_SOURCE)
        self.assertEqual(len(c.issues), 2)
        self.assertEqual(c.offers[0].vendor_code, "B")
        self.assertEqual(c.offers[0].price, Decimal("11"))

    def test_observed_xml_contract(self):
        c = parse_catalog(xml(), XML_SOURCE)
        self.assertEqual(len(c.offers), 2)
        self.assertEqual(c.offers[0].product_code, "SAURES:201")
        self.assertEqual(c.offers[0].vendor_code, "TEST-1")
        self.assertEqual(c.offers[1].vendor_code, "")
        self.assertEqual(c.offers[0].price, Decimal("123.45"))
        self.assertEqual(c.offers[0].currency, "RUB")
        self.assertEqual(c.offers[0].category, "Child")

    def test_csv_and_unknown_source_fail_closed(self):
        for source in [CSV_SOURCE, "https://example.org/catalog.xml"]:
            with self.assertRaises(CatalogValidationError):
                parse_catalog(b"sku;price\nX;1", source)

    def test_invalid_offer_and_xml_rejected(self):
        data = xml()
        for bad in [data.replace(b'"shops.dtd"', b'"http://127.0.0.1/x"'),
                    data.replace(b'<!DOCTYPE yml_catalog SYSTEM "shops.dtd">', b'<!DOCTYPE yml_catalog [<!ENTITY x SYSTEM "file:///etc/passwd">]>'),
                    data.replace(b'<price>123.45</price>', b'<price>1e3</price>'),
                    data.replace(b'<price>123.45</price>', b'<price>-1</price>'),
                    data.replace(b'<currencyId>RUR</currencyId>', b'<currencyId>USD</currencyId>'),
                    data.replace(b'offer id="202"', b'offer id="201"'),
                    data.replace(b'<categoryId>2</categoryId>', b'<categoryId>88</categoryId>'),
                    data.replace(b'<name>Test product</name>', b'<name>Test product</name><name>Duplicate</name>'),
                    data.replace(b'<vendorCode>TEST-1</vendorCode>', b'<unknown>new</unknown>'),
                    data.replace(b'<name>Test product</name>', b'<name>&lt;script&gt;</name>'),
                    b'\xff', b'x'*(8*1024*1024+1)]:
            with self.subTest(payload=bad[:100]):
                with self.assertRaises(CatalogValidationError):
                    parse_catalog(bad, XML_SOURCE)

    def test_large_category_chain_is_iterative_and_cycles_rejected(self):
        # Worst-case ordering: deepest child first. A linear resolved-set walk
        # accepts it without recursion; cycles/dangling parents fail closed.
        size=20000
        names={str(i):"category" for i in range(1,size+1)}
        parents={str(i):str(i-1) for i in range(size,1,-1)}
        validate_category_hierarchy(names,parents)
        with self.assertRaises(CatalogValidationError):
            validate_category_hierarchy(names,{**parents,"1":str(size)})
        with self.assertRaises(CatalogValidationError):
            validate_category_hierarchy(names,{**parents,"1":"unknown"})

    def test_disabled_product_only_unchanged_historical_line(self):
        original={"name":"existing-child","product_code":"SAURES:201","qty":2,"rate":"10.00","discount_percentage":5,"discount_amount":"1.0"}
        prior=index_previous_lines([original])
        self.assertTrue(unchanged_historical_line({**original,"qty":"2.0","rate":10,"amount":20},prior))
        for patch in ({"name":"new-child"},{"name":""},{"product_code":"SAURES:202"},{"qty":3},{"rate":"11"},
                      {"discount_percentage":0},{"discount_amount":0},{"rate":"NaN"},{"qty":True}):
            with self.subTest(patch=patch):
                self.assertFalse(unchanged_historical_line({**original,**patch},prior))
        self.assertFalse(unchanged_historical_line(original,{}))  # New record / conversion.
        with self.assertRaises(ValueError):
            index_previous_lines([original,original])

    def test_preview_no_price_write_and_idempotent(self):
        c = parse_catalog(xml(), XML_SOURCE)
        plan = build_plan(c, {}, "test-manager")
        self.assertEqual(plan.public()["counts"], {"create": 2, "update": 0, "unchanged": 0})
        for change in plan.changes:
            self.assertNotIn("standard_rate", change.fields)
            self.assertEqual(change.fields["disabled"], 1)
            self.assertFalse(change.write_price)
        existing = simulated_existing(plan)
        repeat = build_plan(c, existing, "test-manager")
        self.assertEqual(repeat.public()["counts"]["unchanged"], 2)
        self.assertNotEqual(repeat.preview_sha256, plan.preview_sha256)
        old = existing["SAURES:201"]["standard_rate"] = 999
        updated = parse_catalog(xml().replace(b"123.45", b"222.00"), XML_SOURCE)
        p = build_plan(updated, existing, "test-manager")
        self.assertNotIn("standard_rate", p.changes[0].fields)
        self.assertEqual(existing["SAURES:201"]["standard_rate"], old)
        self.assertNotIn("disabled", p.changes[0].fields)

    def test_price_confirmation_exact_hash_and_replay(self):
        c = parse_catalog(xml(), XML_SOURCE)
        with self.assertRaises(CatalogValidationError):
            build_plan(c, {}, "test-manager", "0"*64)
        p = build_plan(c, {}, "test-manager", c.sha256)
        self.assertEqual(p.changes[0].fields["standard_rate"], "123.45")
        self.assertEqual(p.changes[0].fields[PRICE_HASH], c.sha256)
        self.assertEqual(p.changes[0].fields[PRICE_CURRENCY], "RUB")
        self.assertEqual(p.changes[0].fields[PRICE_ACTOR], "test-manager")
        self.assertEqual(build_plan(c, simulated_existing(p), "test-manager", c.sha256).public()["counts"]["unchanged"], 2)
        self.assertNotEqual(p.preview_sha256, build_plan(c, {}, "different-manager", c.sha256).preview_sha256)

    def test_unmanaged_collision_and_concurrent_snapshot_state(self):
        c = parse_catalog(xml(), XML_SOURCE)
        existing = simulated_existing(build_plan(c, {}, "test-manager"))
        first = build_plan(c, existing, "test-manager")
        existing["SAURES:201"]["modified"] = "2026-12-22 12:01:00"
        self.assertNotEqual(first.preview_sha256, build_plan(c, existing, "test-manager").preview_sha256)
        existing["SAURES:201"][SOURCE_ID] = ""
        with self.assertRaises(CatalogValidationError):
            build_plan(c, existing, "test-manager")


if __name__ == "__main__":
    unittest.main()
