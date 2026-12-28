"""Client source reservation tests. All receipts, locks and documents are in memory."""
from hashlib import sha256
from importlib.util import find_spec
import json
from unittest import SkipTest, TestCase
from unittest.mock import Mock, patch

if not find_spec("frappe"):
    raise SkipTest("Run client import tests in the Frappe CRM image")

from saures_crm import client_import as ci


def client(ref, source):
    return dict(id=ref, dealer=False, data=dict(display_name=ref, kind="Физлицо", legal_name="",
                inn="", kpp="", ogrn="", city="", phone="", email=""),
                deals=[dict(id="DEMO-P", source=source, project="DEMO-Project", pipeline="Main", status="Open")])


def content(*clients):
    return json.dumps(dict(mode="synthetic-demo", clients=clients))


def receipt(owner, source):
    # Legacy receipts have no version or snapshot.
    return {ci.BATCH: json.dumps(dict(source=owner, projects=[["DEMO-P", source]]))}


class ClientSourcesTest(TestCase):
    def setUp(self):
        def replace(obj, name, **kwargs):
            stub = patch.object(obj, name, **kwargs)
            self.addCleanup(stub.stop)
            return stub.start()

        def reject(message, error):
            raise ValueError(message)

        replace(ci, "admin")
        replace(ci, "list_fields", return_value=[])
        replace(ci, "accepted_values", return_value={})
        for method in ("require_permission", "check_links", "get_cp", "duplicates"):
            replace(ci.api, method, return_value=None)
        self.create = replace(ci, "create")
        self.archived = replace(ci.archive, "archived", return_value=False)
        self.frappe = replace(ci, "frappe")
        self.frappe.local.site = "saures-test.localhost"
        self.frappe.conf = {"saures_catalog_test_mode": 1}
        self.frappe.session.user = "Administrator"
        self.frappe.throw.side_effect = reject
        self.frappe.db.get_single_value.return_value = "RUB"
        self.frappe.db.get_value.return_value = None
        self.frappe.db.get_values.return_value = []
        self.saved = []
        self.frappe.get_list.side_effect = lambda dt, **kw: self.saved if dt == ci.api.CREATION_RECEIPT else []
        pipe = Mock(kind=ci.DEAL, active=True, title="Main")
        pipe.name = "Main"
        status = Mock(type="Open")
        status.get.side_effect = {ci.KEY: pipe.name}.get
        self.docs = {ci.PIPE: pipe, ci.DEAL + " Status": status}
        self.frappe.get_doc.side_effect = lambda dt, *args, **kw: self.docs[dt]

    def test_batch_and_saved_duplicates(self):
        first, second = client("DEMO-A", "DEMO-Src"), client("DEMO-B", "DEMO-sRC")
        with self.assertRaisesRegex(ValueError, "Duplicate project source"):
            ci.plan(content(first, second))
        self.saved.extend([receipt(first["id"], "DEMO-Src"), {ci.BATCH: '{"rollback":"cancelled"}'}])
        with self.assertRaisesRegex(ValueError, "Duplicate project source"):
            ci.plan(content(second))
        self.assertEqual(ci.plan(content(client("DEMO-B", "DEMO-other")))[1]["rows"][0]["action"], "create")
        self.frappe.db.get_values.assert_not_called()

    def test_apply_rechecks_current_receipts_after_waiting(self):
        payload = content(client("DEMO-B", "DEMO-source"))
        preview = ci.plan(payload)[1]
        # Concurrent commit is visible only to a locking read.
        self.frappe.db.get_values.return_value = [receipt("DEMO-A", "DEMO-SOURCE")]
        with self.assertRaisesRegex(ValueError, "Duplicate project source"):
            ci.apply_import(payload, preview["preview_sha256"])
        self.frappe.db.get_value.assert_called_with("DocType", ci.api.CP, "name", for_update=True)
        self.assertTrue(self.frappe.db.get_values.call_args.kwargs["for_update"])
        self.create.assert_not_called()

    def test_legacy_replay_requires_original_digest_and_preserves_rollback(self):
        item = client("DEMO-A", "DEMO-Source")
        digest = sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()
        self.saved.extend([receipt("DEMO-A", "DEMO-Source"), receipt("DEMO-B", "DEMO-source")])
        self.frappe.db.get_values.return_value = self.saved
        self.frappe.db.get_value.return_value = ci.key(item["id"])
        self.docs[ci.api.CREATION_RECEIPT] = Mock(target_doctype=ci.api.CP, target_name="A", intent_hash=digest)
        for archived, action in [(False, "unchanged"), (True, "rolled_back")]:
            self.archived.return_value = archived
            self.assertEqual(ci.plan(content(item), lock=True)[1]["rows"][0]["action"], action)
        with self.assertRaisesRegex(ValueError, "Changed source"):
            ci.plan(content(client("DEMO-A", "DEMO-source")), lock=True)

    def test_non_admin_and_non_synthetic_cannot_scan_receipts(self):
        payload = content(client("DEMO-A", "DEMO-Src"))
        with self.assertRaisesRegex(ValueError, "Invalid client batch"):
            ci.plan(payload.replace("synthetic-demo", "real"), lock=True)
        self.frappe.session.user = "manager"
        with self.assertRaisesRegex(ValueError, "Administrator required"):
            ci.plan(payload, lock=True)
        self.frappe.db.get_values.assert_not_called()
        self.frappe.get_list.assert_not_called()
