"""Exercise field policy independently of a running Frappe site."""
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch


def load_policy():
    def reject(message, error):
        raise error(message)

    stub = SimpleNamespace(whitelist=lambda **kwargs: lambda fn: fn, throw=reject,
                           ValidationError=ValueError)
    api = SimpleNamespace(SauresConflict=ValueError, internal_write=None, parse=None,
                          require_permission=None, site_gate=None)
    file = Path(__file__).parents[1] / "saures_crm" / "fields.py"
    spec = importlib.util.spec_from_file_location("saures_crm.fields", file)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"frappe": stub, "saures_crm.counterparty.api": api}):
        spec.loader.exec_module(module)
    return module


fields = load_policy()


def spec(kind, **options):
    data = {"fieldtype": kind, "label": "Тест", **options}
    if kind in ("Select", "MultiSelect"):
        data["options"] = ["Первый", "Второй"]
    return fields._spec(data)


class FieldPolicy(unittest.TestCase):
    def test_native_mapping_and_value_round_trip(self):
        for kind, value in [("Data", "Склад"), ("Small Text", "Строка\nОписание"),
                            ("Int", 30), ("Float", 12.125), ("Date", "2028-02-29"),
                            ("Select", "Первый"), ("MultiSelect", ["Второй", "Первый"]),
                            ("Check", 1), ("URL", "https://example.org/path")]:
            with self.subTest(kind=kind):
                config = spec(kind)
                native = SimpleNamespace(**fields._native(config), fieldname="custom_cfg_" + "a"*32, modified="v1")
                saved = fields._public(native)
                self.assertEqual(saved["fieldtype"], kind)
                self.assertEqual(saved["options"], config["options"])
                normalized = fields._value(saved, value)
                self.assertEqual(fields._value(saved, normalized), normalized)
                if kind == "MultiSelect":
                    self.assertEqual(json.loads(normalized), value)
                else:
                    self.assertEqual(normalized, value)

    def test_unsafe_input(self):
        for kind, value in [("Data", "<script>"), ("Int", "2.1"), ("Int", 2**31),
                            ("Float", "NaN"), ("Float", "1.0000000001"), ("Date", "2027-02-29"),
                            ("Check", 2), ("URL", "javascript:alert(1)"), ("Select", "Чужой"),
                            ("MultiSelect", ["Первый", "Первый"]), ("MultiSelect", ["Чужой"])]:
            with self.subTest(kind=kind, value=value), self.assertRaises(ValueError):
                fields._value(spec(kind), value)

    def test_reject_system_fields_and_hidden_mandatory(self):
        for settings in ({"fieldname": "status", "modified": "v1"}, {"read_only": 1},
                         {"state": "hidden", "required": True}, {"state": "archived", "required": True},
                         {"modified": "v1"}, {"position": -1}, {"label": "<b>Условие</b>"}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                spec("Data", **settings)

    def test_required_and_archival(self):
        for kind in fields.TYPES:
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                fields._value(spec(kind, required=True), "")
        archived = fields._native(spec("Data", state="archived"))
        self.assertEqual((archived["hidden"], archived["read_only"], archived["reqd"]), (1, 1, 0))
        hidden = fields._native(spec("Data", state="hidden"))
        self.assertEqual((hidden["hidden"], hidden["read_only"], hidden["reqd"]), (1, 0, 0))

    def test_reject_lossy_changes(self):
        old = SimpleNamespace(**fields._native(spec("Data")), fieldname="custom_cfg_"+"a"*32, modified="v1")
        with self.assertRaises(ValueError):
            fields._preview("Contact", spec("Int"), old)
        with patch.object(fields.frappe, "db", SimpleNamespace(get_values=lambda *args, **kwargs: ["Чужой"]), create=True):
            with patch.object(fields, "parse", lambda fn, *args: fn(*args)), self.assertRaises(ValueError):
                fields._preview("Contact", spec("Select"), old)


if __name__ == "__main__":
    unittest.main()
