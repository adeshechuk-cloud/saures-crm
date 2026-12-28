"""Receipt compatibility tests. No site, database or stored products."""
from importlib.util import find_spec
import json
from unittest import SkipTest, TestCase
from unittest.mock import Mock, patch

if not find_spec("frappe"):
    raise SkipTest("Run receipt tests in the Frappe CRM image")

from saures_crm.catalog_import import api, planner as p


class PriceRollbackTest(TestCase):
    def rollback(self, before, after, actual):
        product = Mock()
        product.name = actual["name"]
        product.get.side_effect = actual.get
        product.update.side_effect = actual.update
        receipt = Mock(owner="manager", target_doctype="CRM Product",
                       custom_saures_batch=json.dumps({"rows": [{"before": before, "after": after}]}))
        with (patch.object(api, "frappe") as frappe, patch.object(api, "_gate", return_value="manager"),
              patch.object(api, "internal_write"), patch.object(api, "record_batch") as record):
            frappe.get_doc.side_effect = [receipt, product]
            frappe.db.get_value.return_value = None
            result = api.rollback_import("synthetic")
            self.assertEqual(product.save.called, result["rolled_back"])
            self.assertEqual(record.called, result["rolled_back"])
            return result["rolled_back"]

    def test_partial_rollback_and_old_receipts(self):
        before = p.normalize({**dict.fromkeys(p.FIELDS), "name": "DEMO-A", p.PRICE_HASH: "a"*64,
                              p.MASK: "1000001", p.RATES[-1]: 25, p.RATES[0]: 30, "standard_rate": 30})
        old = {**before, p.PRICE_HASH: "b"*64, p.RATES[0]: "33", "standard_rate": "33"}
        partial = {**old, p.ORIGINS: json.dumps({"6": {"sha256": before[p.PRICE_HASH]}})}
        actual = partial.copy()
        self.assertTrue(self.rollback(before, partial, actual))
        self.assertEqual(actual, before)
        old.pop(p.ORIGINS)
        legacy_before = before.copy()
        legacy_before.pop(p.ORIGINS)
        self.assertFalse(self.rollback(legacy_before, old, partial.copy()))
        self.assertTrue(self.rollback(legacy_before, old, {**old, p.ORIGINS: ""}))

    def test_write_requires_migrated_schema(self):
        with patch.object(api, "frappe") as frappe:
            frappe.local.site = api.SITE
            frappe.conf = {"saures_catalog_test_mode": 1}
            frappe.session.user = "manager"
            frappe.get_roles.return_value = ["System Manager"]
            frappe.has_permission.return_value = True
            frappe.throw.side_effect = ValueError
            meta = frappe.get_meta.return_value
            meta.has_field.return_value = False
            self.assertEqual(api._gate(), "manager")
            with self.assertRaises(ValueError):
                api._gate(write=True)
            meta.has_field.assert_called_once_with(p.ORIGINS)
            meta.has_field.return_value = True
            self.assertEqual(api._gate(write=True), "manager")
