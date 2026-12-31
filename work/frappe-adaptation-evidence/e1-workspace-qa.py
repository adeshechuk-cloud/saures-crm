"""Offline AT-04-06 sample. Run with python -I -B e1-workspace-qa.py."""
import json
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

support = runpy.run_path(str(Path(__file__).with_name("e1-b01-acceptance.py")))
src = support["Sources"](None)
app = support["APP"]


class RoleAssignment(unittest.TestCase):
    def test_workspace_role_hooks(self):
        # Only Frappe's document and framework boundary are simulated.
        frappe = NS(local=NS(site="fixture.invalid"), conf={}, PermissionError=PermissionError,
                    get_roles=lambda: ["Sales User"], throw=Mock(side_effect=PermissionError))
        with patch.dict(sys.modules, {"frappe": frappe}):
            hooks = src.load(app + "hooks.py", "fixture.hooks").doc_events["User"]
            self.assertEqual(hooks["validate"], "saures_crm.users.check_staff_roles")
            self.assertEqual(hooks["before_insert"], "saures_crm.users.set_staff_roles")
            install = src.load(app + "counterparty/install.py", "fixture.counterparty.install")
            users = src.load(app + "users.py", "fixture.users")
            sales = NS(role="Sales User")
            manager = NS(role="System Manager")
            previous = NS(roles=[sales])
            doc = NS(name="fixture", user_type="System User", roles=[sales, manager],
                     flags=NS(), append_roles=Mock(), is_new=lambda: False,
                     get_doc_before_save=lambda: previous)
            with self.assertRaises(PermissionError):
                users.check_staff_roles(doc)
            self.assertIs(frappe.throw.call_args.args[1], PermissionError)
            # Controls: retaining and removing an existing assignment are permitted by this hook.
            previous.roles = [sales, manager]
            users.check_staff_roles(doc)
            doc.roles = [sales]
            users.check_staff_roles(doc)
            frappe.throw.assert_called_once()
            frappe.local.site = install.SYNTHETIC_SITE
            frappe.conf = {"saures_catalog_test_mode": 1}
            doc.is_new = lambda: True
            users.set_staff_roles(doc)
            doc.append_roles.assert_not_called()
            frappe.get_roles = lambda: ["System Manager"]
            users.set_staff_roles(doc)
            doc.append_roles.assert_called_once_with("System Manager", "Sales Manager", "Sales User")


if __name__ == "__main__":
    result = unittest.main(exit=False).result
    ok = result.testsRun == 1 and result.wasSuccessful() and not result.skipped
    print(json.dumps({"case": "AT-04-06", "revision": src.revision, "worktree": True,
                      "inputs_sha256": src.hashes, "synthetic": True, "review": "REVIEW_PENDING",
                      "status": "PARTIAL" if ok else "FAIL",
                      "scope": "User validation and automatic role defaults only",
                      "remaining": "Frappe authorization, scope, expiry, audit and active sessions",
                      "deployment_allowed": False}))
    raise SystemExit(int(not ok))
