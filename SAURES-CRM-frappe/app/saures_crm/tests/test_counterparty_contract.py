import ast
import json
from pathlib import Path
import unittest
from saures_crm.counterparty.validation import counterparty_data,intent_hash,KINDS,native_deal_patch
from saures_crm.counterparty.identity import protected_identity, linked_org_name_changed, CP_LINK, PRODUCT_SOURCE_ID


def data(kind="Физлицо", **values):
    p={"display_name":"Synthetic same name","kind":kind,"legal_name":"", "inn":"", "kpp":"", "ogrn":"", "city":"", "phone":"", "email":""}
    p.update(values); return p


class CounterpartyContract(unittest.TestCase):
    def test_exact_kind_and_requisites_format_not_identity_proof(self):
        self.assertEqual(counterparty_data(data(inn="001234567890"))["inn"], "001234567890")
        self.assertEqual(counterparty_data(data("ИП",legal_name="Synthetic IP",inn="001234567890",ogrn="123456789012345"))["kind"],"ИП")
        self.assertEqual(counterparty_data(data("Организация",legal_name="Synthetic organization",inn="0012345678",kpp="001234567",ogrn="1234567890123"))["kind"],"Организация")
        for p in (data("Клиент"),data("ИП"),data(kpp="001234567"),data("ИП",legal_name="IP",inn="1234567890"),data(email="invalid"),data(phone="not phone"),data(display_name="<script>"),{**data(),"owner":"admin"}):
            with self.assertRaises(ValueError):counterparty_data(p)

    def test_intent_digest_binds_actual_identity_and_target(self):
        args=["lead-1","cp-1","manager","Qualification",None,"org-1"]
        h=intent_hash(*args)
        self.assertEqual(h,intent_hash(*args))
        for i in range(len(args)):
            diff=list(args);diff[i]="different";self.assertNotEqual(h,intent_hash(*diff))

    def test_pinned_native_conversion_envelope_normalizes_status_and_probability_echo(self):
        ids={"counterparty":"cp-1","owner":"manager","organization":"org-1","contact":None}
        native={"__newDocument":True,"doctype":"CRM Deal","status":"Qualification"}
        self.assertEqual(native_deal_patch(native,**ids),("Qualification",None))
        self.assertEqual(native_deal_patch({"status":"Qualification"},**ids),("Qualification",None))
        self.assertEqual(native_deal_patch({**native,"probability":10},**ids),("Qualification",10))
        self.assertEqual(native_deal_patch(json.dumps({**native,"deal_owner":"manager","custom_saures_counterparty":"cp-1","organization":"org-1","contact":""}),**ids),("Qualification",None))
        self.assertEqual(native_deal_patch({"__newDocument":True,"doctype":"CRM Deal"},**ids),(None,None))
        for payload in ({**native,"__newDocument":False},{**native,"__newDocument":1},{**native,"doctype":"CRM Lead"},
                        {**native,"deal_owner":"other"},{**native,"custom_saures_counterparty":"other"},{**native,"organization":"other"},
                        {**native,"contact":"other"},{**native,"lead":"other"},{**native,"owner":"other"},
                        {**native,"name":"other"},{**native,"products":[]},{**native,"converted":1},{**native,"ignore_permissions":True},
                        {**native,"status":""},{**native,"probability":True},{**native,"probability":float("nan")},
                        {**native,"probability":101},{"probability":10},'{"status":"Qualification","status":"Other"}',[] ):
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    native_deal_patch(payload,**ids)

    def test_protected_identity_rename_policy_and_linked_org_title(self):
        related={CP_LINK:"cp-1", "organization_name":"Original"}
        self.assertTrue(linked_org_name_changed("CRM Organization", related, {**related,"organization_name":"Changed"}))
        self.assertFalse(linked_org_name_changed("CRM Organization", related, related))
        self.assertFalse(linked_org_name_changed("CRM Organization", {"organization_name":"Original"}, {"organization_name":"Changed"}))
        self.assertFalse(linked_org_name_changed("Contact", related, {**related,"organization_name":"Changed"}))
        for dt in ("Saures Counterparty","Saures Lead Conversion"):
            self.assertTrue(protected_identity(dt, {}, "id"))
        for dt in ("CRM Organization","Contact","CRM Lead","CRM Deal"):
            self.assertTrue(protected_identity(dt, related, "linked"))
            self.assertFalse(protected_identity(dt, {}, "unrelated"))
        self.assertTrue(protected_identity("CRM Product",{PRODUCT_SOURCE_ID:"123"},"renamed-id"))
        self.assertTrue(protected_identity("CRM Product",{"product_code":"SAURES:123"},"renamed-id"))
        self.assertTrue(protected_identity("CRM Product",None,"SAURES:123"))
        self.assertFalse(protected_identity("CRM Product",{"product_code":"MANUAL"},"MANUAL"))

    def test_manifest_and_native_resource_guard_contract(self):
        pkg=Path(__file__).parent.parent/'saures_crm'
        d=pkg/'saures_crm'/'doctype'
        cp=json.loads((d/'saures_counterparty'/'saures_counterparty.json').read_text(encoding='utf-8'))
        receipt=json.loads((d/'saures_lead_conversion'/'saures_lead_conversion.json').read_text(encoding='utf-8'))
        self.assertEqual(cp["autoname"],"hash")
        self.assertEqual(next(x for x in cp["fields"] if x["fieldname"]=="kind")["options"].splitlines(),list(KINDS))
        self.assertEqual(receipt["autoname"],"field:lead")
        self.assertEqual(next(x for x in receipt["fields"] if x["fieldname"]=="lead")["unique"],1)
        self.assertTrue(all(not x.get("write") and not x.get("delete") for x in receipt["permissions"]))
        viewer=next(x for x in cp["permissions"] if x["role"]=="SAURES Viewer")
        self.assertEqual(viewer["read"],1);self.assertFalse(viewer.get("write") or viewer.get("create"))
        hooks=(pkg/'hooks.py').read_text(encoding='utf-8')
        self.assertIn('"crm.fcrm.doctype.crm_lead.crm_lead.convert_to_deal"',hooks)
        self.assertIn('"CRM Lead": {"validate": "saures_crm.counterparty.guards.guard_sales"',hooks)
        self.assertIn('"CRM Deal": {"validate": "saures_crm.counterparty.guards.guard_sales"',hooks)
        ast_hooks=ast.parse(hooks)
        events=next(ast.literal_eval(node.value) for node in ast_hooks.body if isinstance(node,ast.Assign) and any(isinstance(target,ast.Name) and target.id=="doc_events" for target in node.targets))
        for dt in ("CRM Product","Saures Counterparty","Saures Lead Conversion","CRM Organization","Contact","CRM Lead","CRM Deal"):
            self.assertEqual(events[dt]["before_rename"],"saures_crm.counterparty.guards.guard_identity_rename")
        self.assertEqual(events["CRM Product"]["on_trash"],"saures_crm.catalog_import.guards.guard_product_delete")
        self.assertTrue((pkg/'ui_setup.py').is_file());self.assertTrue((pkg/'www'/'saures.html').is_file())

if __name__ == "__main__": unittest.main()
