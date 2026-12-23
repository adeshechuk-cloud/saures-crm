"""Exercise the conversion RPC policy without requiring a running Frappe site."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest


def load_conversion(namespace):
    source = Path(__file__).parent.parent / "saures_crm" / "counterparty" / "conversion.py"
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "convert_to_deal")
    function.decorator_list = []
    future = ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0)
    exec(compile(ast.fix_missing_locations(ast.Module(body=[future, function], type_ignores=[])), str(source), "exec"), namespace)
    return namespace["convert_to_deal"]


class Conflict(Exception):
    pass


class Record(SimpleNamespace):
    def get(self, field):
        return getattr(self, field, None)

    def check_permission(self, permission):
        return None


class ConversionRetry(unittest.TestCase):
    def setUp(self):
        self.source = Record(name="lead-1", custom_saures_counterparty="cp-1", lead_owner="manager", converted=1)
        self.cp = Record(name="cp-1", native_contact=None, native_organization=None)
        self.receipt = Record(counterparty="cp-1", lead_owner="manager", signature="intent", deal="deal-1")
        self.previous = Record(name="deal-1", lead="lead-1", custom_saures_counterparty="cp-1", deal_owner="manager")
        self.reads = []

        def get_doc(doctype, name, **kwargs):
            self.reads.append((doctype, name))
            return {"CRM Lead": self.source, "Saures Lead Conversion": self.receipt, "CRM Deal": self.previous}[(doctype)]

        def throw(message, error):
            raise error(message)

        frappe = SimpleNamespace(
            db=SimpleNamespace(exists=lambda doctype, name: doctype == "Saures Lead Conversion",
                               get_value=lambda doctype, name, field: 10),
            get_doc=get_doc, get_roles=lambda user: ["Sales User"], throw=throw,
            ValidationError=ValueError, PermissionError=PermissionError,
        )
        namespace = {
            "frappe": frappe, "CP": "Saures Counterparty", "RECEIPT": "Saures Lead Conversion",
            "LINK": "custom_saures_counterparty", "SauresConflict": Conflict,
            "site_gate": lambda write: "manager", "require_permission": lambda *args: None,
            "get_cp": lambda *args, **kwargs: self.cp,
            "native_deal_patch": lambda *args, **kwargs: (None, None),
            "valid_status": lambda *args: "Qualification",
            "_status": lambda *args: "Open", "intent_hash": lambda *args: "intent",
            "hmac": SimpleNamespace(compare_digest=lambda left, right: left == right),
        }
        self.convert = load_conversion(namespace)

    def test_fail_rejects_existing_receipt(self):
        with self.assertRaisesRegex(Conflict, "Lead already converted"):
            self.convert("lead-1", if_converted="Fail")
        self.assertNotIn(("CRM Deal", "deal-1"), self.reads)

    def test_return_existing_checks_and_returns_matching_deal(self):
        self.assertEqual(self.convert("lead-1", if_converted="Return Existing"), "deal-1")
        self.assertIn(("CRM Deal", "deal-1"), self.reads)

    def test_return_existing_rejects_changed_receipt(self):
        self.receipt.signature = "different"
        with self.assertRaisesRegex(Conflict, "Conversion request differs"):
            self.convert("lead-1", if_converted="Return Existing")

    def test_native_probability_echo_must_match_configured_status(self):
        self.convert.__globals__["native_deal_patch"] = lambda *args, **kwargs: ("Qualification", 11)
        with self.assertRaisesRegex(Conflict, "Conversion status probability differs"):
            self.convert("lead-1", if_converted="Return Existing")
        self.convert.__globals__["native_deal_patch"] = lambda *args, **kwargs: ("Qualification", 10)
        self.assertEqual(self.convert("lead-1", if_converted="Return Existing"), "deal-1")


if __name__ == "__main__":
    unittest.main()
