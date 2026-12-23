import unittest
from saures_crm.ui_setup import FIELD, append_counterparty_section

class NativeLayoutTests(unittest.TestCase):
    def test_native_contacts_and_custom_layout_preserved(self):
        original=[{"name":"contacts_section","editable":False,"contacts":[]}, {"name":"org","columns":[{"fields":["organization"]}]}]
        updated, changed=append_counterparty_section(original,"Side Panel")
        self.assertTrue(changed)
        self.assertEqual(updated[0],original[0])
        self.assertEqual(updated[2],original[1])
        self.assertEqual(updated[1]["columns"][0]["fields"],[FIELD])
        self.assertEqual(len(original),2)
        repeated, changed=append_counterparty_section(updated,"Side Panel")
        self.assertFalse(changed)
        self.assertEqual(repeated,updated)

    def test_data_tabs_keep_product_lines(self):
        original=[{"name":"first_tab","sections":[{"name":"products","columns":[{"fields":["products"]}]}]}]
        updated, changed=append_counterparty_section(original,"Data Fields")
        self.assertTrue(changed)
        self.assertEqual(updated[0]["sections"][1],original[0]["sections"][0])

    def test_no_duplicate_when_field_already_configured(self):
        for field in (FIELD,{"fieldname":FIELD}):
            layout=[{"name":"custom","columns":[{"fields":[field]}]}]
            self.assertEqual(append_counterparty_section(layout,"Quick Entry"),(layout,False))

    def test_bad_shape_and_name_collision_rejected(self):
        for layout in (None,[],{"sections":[]},[{"sections":[]}], [{"name":"saures_counterparty_section"}]):
            with self.assertRaises(ValueError):
                append_counterparty_section(layout,"Side Panel")

if __name__ == "__main__":
    unittest.main()
