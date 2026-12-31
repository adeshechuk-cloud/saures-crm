"""Offline fixtures only, no runtime required."""
from pathlib import Path
import json
import runpy
import sqlite3
import unittest
from unittest.mock import patch

mfa = runpy.run_path(str(Path(__file__).with_name("e1-mfa-status.py")))


class Policy(unittest.TestCase):
    def test_aggregate_only(self):
        with sqlite3.connect(":memory:") as db:
            db.executescript("""
            CREATE TABLE tabUser(name TEXT,enabled INTEGER,user_type TEXT);
            CREATE TABLE tabRole(name TEXT,two_factor_auth INTEGER,disabled INTEGER);
            CREATE TABLE `tabHas Role`(parent TEXT,role TEXT,parenttype TEXT,parentfield TEXT);
            INSERT INTO tabUser VALUES ('Administrator',1,'System User'),('Guest',1,'System User'),
              ('staff',1,'System User'),('disabled',0,'System User'),('web',1,'Website User'),
              ('disabled_role',1,'System User'),('other',1,'System User');
            INSERT INTO tabRole VALUES ('one',1,0),('two',1,0),('inactive',1,1);
            INSERT INTO `tabHas Role` VALUES ('staff','one','User','roles'),('staff','two','User','roles'),
              ('disabled_role','inactive','User','roles'),('other','one','Workspace','roles'),
              ('other','two','User','unrelated'),('disabled','one','User','roles');
            """)
            db.execute("PRAGMA query_only=ON")
            self.assertEqual(db.execute(mfa["ROLES"]).fetchall(), [(3, 1)])
        db.close()

    def test_not_evidence_of_login(self):
        result = mfa["summary"]("[true,true,3,3]")
        self.assertFalse(result["login_checked"])
        self.assertFalse(result["enrollment_checked"])
        self.assertEqual(result["status"], "REVIEW_PENDING")
        self.assertFalse(mfa["summary"]("[false,false,0,0]")["global_enabled"])

    def test_no_untrusted_output(self):
        for data in ([1, True, 2, 1], [False, False, 1, 2], [True, True, 0, -1],
                     [True, True, 1, False], [True, True, 1, 0, "raw"], {}, "message"):
            with self.assertRaises(ValueError):
                mfa["summary"](json.dumps(data))

    def test_invalid_target_stops_before_runtime(self):
        with patch.object(runpy, "run_path") as runtime:
            for image, project in [("latest", "saures-frappe-" + "a"*12), ("sha256:"+"b"*64, "other")]:
                with self.assertRaises(ValueError):
                    mfa["inspect"](image, project)
            runtime.assert_not_called()

    def test_builtin_flags_only(self):
        result = mfa["summary"]("[false,true,false,true,true,false]", True)
        self.assertFalse(result["global_enabled"])
        self.assertTrue(result["builtin_has_system_manager"])
        self.assertFalse(result["system_manager_mfa"])
        self.assertFalse(result["login_checked"])
        for row in ([True]*5, [True]*4+[False,True], [True]*5+["raw"]):
            with self.assertRaises(ValueError):
                mfa["summary"](json.dumps(row), True)

    def test_builtin_probe_boundaries(self):
        from contextlib import redirect_stdout
        import io
        import sys
        from types import SimpleNamespace as NS
        from unittest.mock import Mock
        db = Mock()
        db.sql.side_effect = [[], [("enable_two_factor_auth", "1"), ("two_factor_method", "OTP App")],
                              [(1, 1)]]
        role = Mock(return_value=True)
        frappe = NS(db=db, destroy=Mock(), get_roles=lambda _:["System Manager"],
                    twofactor=NS(two_factor_is_enabled_for_=role))
        config = dict(saures_b01=1, pause_scheduler=0, disable_scheduler=0,
                      saures_telephony_network=0, saures_local_owner="mock", db_host="db")
        ops = NS(SITE="saures-test.localhost", SAFETY={}, connect=lambda:frappe,
                 owner=lambda:"mock", site_config=lambda:config)
        buf = io.StringIO()
        with patch.dict(sys.modules, {"ops":ops, "frappe":frappe}), patch.object(sys,"path",sys.path.copy()), redirect_stdout(buf):
            exec(mfa["probe_source"](True), {})
        role.assert_called_once_with("Administrator")
        db.rollback.assert_called_once()
        frappe.destroy.assert_called_once()
        self.assertTrue(mfa["summary"](buf.getvalue(), True)["builtin_role_mfa"])
        self.assertNotIn("Administrator", buf.getvalue())

    def test_probe_read_only(self):
        src = mfa["probe_source"]()
        compile(src, "probe", "exec")
        self.assertIn("START TRANSACTION READ ONLY", src)
        self.assertIn("frappe.db.rollback()", src)
        self.assertNotIn("commit(", src)
        self.assertNotIn("otpsecret", src)


if __name__ == "__main__":
    unittest.main()
