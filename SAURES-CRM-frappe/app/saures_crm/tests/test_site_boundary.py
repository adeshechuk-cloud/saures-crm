"""No site, DB or actual invitations. Exercise registered hooks and RPC entry points."""
from importlib.util import find_spec, module_from_spec, spec_from_file_location
from pathlib import Path
from unittest import SkipTest, TestCase
from unittest.mock import Mock, patch

from saures_crm.counterparty.install import QUALIFICATION_SITE, SYNTHETIC_SITE, synthetic_site

MODE = {"saures_catalog_test_mode": 1}
INVALID = [
    (QUALIFICATION_SITE, {"saures_catalog_test_mode": 0, "saures_qualification": 1}),
    (QUALIFICATION_SITE, MODE), ("other.localhost", MODE), (SYNTHETIC_SITE, {}),
    (SYNTHETIC_SITE, {**MODE, "saures_qualification": 1}),
    (SYNTHETIC_SITE, {**MODE, "saures_qualification": ""}),
    *((SYNTHETIC_SITE, {"saures_catalog_test_mode": value}) for value in [0, "1", 1.0, True]),
]


class SiteTest(TestCase):
    def test_profiles(self):
        for site, conf in INVALID:
            self.assertFalse(synthetic_site(site, conf))
        for conf in (MODE, {**MODE, "saures_qualification": 0}):
            self.assertTrue(synthetic_site(SYNTHETIC_SITE, conf))


class BoundaryTest(TestCase):
    @classmethod
    def setUpClass(cls):
        if not find_spec("frappe"):
            raise SkipTest("Run RPC and hook tests in the Frappe image")

    def test_denied_before_access(self):
        from saures_crm import client_import as ci, users
        from saures_crm.catalog_import import api
        for site, conf in INVALID:
            with self.subTest(site=site, conf=conf), patch.object(ci, "frappe") as f, \
                    patch.object(api, "frappe", f), patch.object(users, "frappe", f), patch.object(ci, "admin") as admin:
                f.local.site, f.conf = site, conf
                f.throw.side_effect = PermissionError
                f.get_roles.return_value = ["System Manager"]
                f.session.user = "Administrator"
                doc = Mock(user_type="System User", role="Sales User")
                users.set_staff_roles(doc)
                doc.append_roles.assert_not_called()
                for fn, args in [(ci.preview_import, ("",)), (ci.apply_import, ("", "")),
                                 (ci.rollback_import, ("",)), (users.set_invitation_role, (doc,)),
                                 (api._gate, (True,)), (api._gate, (False,))]:
                    with self.assertRaises(PermissionError):
                        fn(*args)
                self.assertEqual(doc.role, "Sales User")
                admin.assert_not_called()
                f.get_roles.assert_not_called()
                self.assertFalse(f.db.mock_calls)

    def test_outside_synthetic_no_new_administrator(self):
        from saures_crm import users
        with patch.object(users, "frappe") as f:
            f.local.site, f.conf = QUALIFICATION_SITE, {"saures_qualification": 1}
            f.throw.side_effect = PermissionError
            doc = Mock(roles=[Mock(role="System Manager")])
            doc.name = "staff"
            doc.is_new.return_value = True
            with self.assertRaises(PermissionError):
                users.check_staff_roles(doc)
            doc.is_new.return_value = False
            for doc.name in ("staff", "Guest"):
                for prior in (None, Mock(roles=[Mock(role="Sales User")])):
                    doc.get_doc_before_save.return_value = prior
                    with self.assertRaises(PermissionError):
                        users.check_staff_roles(doc)
            doc.get_doc_before_save.return_value = Mock(roles=list(doc.roles))
            users.check_staff_roles(doc)
            doc.roles = []
            users.check_staff_roles(doc)


class StaffDefaultsTest(TestCase):
    def test_synthetic_staff(self):
        spec = spec_from_file_location("saures_crm.users", Path(__file__).parents[1] / "saures_crm/users.py")
        users = module_from_spec(spec)
        f = Mock()
        with patch.dict("sys.modules", frappe=f):
            spec.loader.exec_module(users)
            f.local.site, f.conf = SYNTHETIC_SITE, MODE
            doc = Mock(user_type="System User")
            users.set_invitation_role(doc)
            self.assertEqual(doc.role, "Sales User")
            f.get_roles.return_value = ["Sales User"]
            users.set_staff_roles(doc)
            doc.append_roles.assert_not_called()
            f.get_roles.return_value = ["System Manager"]
            users.set_staff_roles(doc)
            doc.append_roles.assert_called_once_with("Sales User")
            doc.roles = [Mock(role="Sales User")]
            doc.is_new.return_value = True
            users.check_staff_roles(doc)
            f.throw.assert_not_called()
            f.throw.side_effect = PermissionError
            for role in ("System Manager", "Sales Manager"):
                with self.subTest(role=role), self.assertRaises(PermissionError):
                    doc.roles = [Mock(role="Sales User"), Mock(role=role)]
                    users.check_staff_roles(doc)
            doc.is_new.return_value = False
            users.check_staff_roles(doc)
            doc.status = "Accepted"
            users.check_invitation_role(doc)
            doc.role = "System Manager"
            doc.has_value_changed.return_value = True
            with self.assertRaises(PermissionError):
                users.check_invitation_role(doc)
            doc.has_value_changed.return_value = False
            users.check_invitation_role(doc)
            doc.status = "Cancelled"
            users.check_invitation_role(doc)
