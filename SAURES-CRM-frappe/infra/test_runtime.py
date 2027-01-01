"""Offline Framework adapter and isolated site bootstrap tests."""
from datetime import datetime
from decimal import Decimal
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import tarfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import UUID

import framework_json as codec
import ops
import runtime


class JsonTests(unittest.TestCase):
    def test_request(self):
        record = {"город": "Москва", "rows": [True, False, None, 5]}
        encoded = codec.dumps(record)
        for data in (encoded, bytearray(encoded), memoryview(encoded), encoded.decode()):
            self.assertEqual(codec.loads(data), record)

    def test_reject_invalid(self):
        for data in (b"\xff", b"NaN", "-Infinity", "Infinity", "{", None):
            with self.assertRaises(codec.JSONDecodeError):
                codec.loads(data)

    def test_numeric_and_unicode_limits(self):
        for data in ('1e309', '-1e400', r'{"k":["\ud800"]}', r'{"\udc00":1}', '"\ud800"'):
            with self.subTest(data=repr(data)), self.assertRaises(codec.JSONDecodeError):
                codec.loads(data)
        self.assertEqual(codec.loads(r'"\ud83d\udc31"'), "🐱")
        self.assertEqual(codec.loads(r'"\\ud800"'), r"\ud800")

    def test_handler(self):
        stamp = datetime(2026, 12, 29, 7, 30)
        key = UUID(int=1)
        flags = codec.OPT_PASSTHROUGH_DATETIME | codec.OPT_NON_STR_KEYS
        data = codec.dumps({1: stamp, "id": key, "price": Decimal("12.00")}, str, flags)
        self.assertEqual(codec.loads(data), {"1": str(stamp), "id": str(key), "price": "12.00"})
        with self.assertRaises(codec.JSONEncodeError):
            codec.dumps(object())
        with self.assertRaises(ValueError):
            codec.dumps({}, option=128)


class StaffInvitations(unittest.TestCase):
    def test_invite_forms_default_to_sales_user(self):
        patch_text = (Path(__file__).parent / "frontend.patch").read_text()
        self.assertNotIn("права администратора", "\n".join(
            line for line in patch_text.splitlines() if line.startswith("+")))
        for component in ("Settings/InviteUserPage", "Modals/AddExistingUserModal", "Setup/SetupInvite"):
            with self.subTest(component=component):
                section = patch_text.split("+++ b/src/components/" + component + ".vue\n", 1)[1].split("\n--- ", 1)[0]
                additions = "\n".join(line for line in section.splitlines() if line.startswith("+"))
                self.assertIn("Sales User", additions)
                self.assertNotIn("System Manager", additions)


class GatewayIsolation(unittest.TestCase):
    target = "crm.api.connector.ensure_gateway_client"

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        sites = root / "sites"
        (root / "apps").mkdir()
        (sites / "assets").mkdir(parents=True)
        site = "saures-test.localhost"
        self.enterContext(patch.multiple(ops, BENCH=root, SITES=sites, SITE=site, SITE_DIR=sites / site,
                                         owner=lambda: "a" * 64, dbroot=lambda: "b" * 64))
        self.enterContext(patch.object(ops.os, "chdir"))
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE `tabOAuth Client` (name, app_name, default_redirect_uri, redirect_uris)")
        self.frappe = SimpleNamespace(
            __version__="16.67.1+saures.2", local=SimpleNamespace(site=site), conf={},
            flags=SimpleNamespace(in_install="crm"), init=Mock(), connect=Mock(), destroy=Mock(),
            get_installed_apps=lambda: ["frappe", "crm", "saures_crm"],
            db=SimpleNamespace(sql=lambda q, v: self.db.execute(q.replace("%s", "?"), v).fetchall(),
                               commit=Mock()))
        self.original = Mock(side_effect=AssertionError("upstream registration ran"))
        self.connector = SimpleNamespace(CLIENT_ID="mcp-gateway", ensure_gateway_client=self.original)
        self.hooks = SimpleNamespace(after_install=["crm.install.after_install", self.target,
                                     "frappe.search.sqlite_search.build_index_in_background"],
                                     after_migrate=[self.target])
        self.crm = SimpleNamespace(__version__="16.10.0", hooks=self.hooks)
        self.installer = SimpleNamespace(_new_site=Mock(side_effect=self.new_site), install_app=Mock())
        self.scheduler = SimpleNamespace(toggle_scheduler=Mock())
        self.enterContext(patch.dict("sys.modules", {
            "frappe": self.frappe, "frappe.installer": self.installer, "frappe.utils.scheduler": self.scheduler,
            "crm": self.crm, "crm.api": SimpleNamespace(connector=self.connector),
        }))

    def new_site(self, db, site, **kw):
        self.assertEqual((db, site, kw["install_apps"], kw["force"]), ("saures_test_" + "a"*12, ops.SITE, ["crm"], False))
        ops.SITE_DIR.mkdir()
        ops.write_json(ops.SITE_DIR / "site_config.json", {})
        self.connector.ensure_gateway_client()

    def test_init_intercepts_only_once_and_never_adopts(self):
        ops.init_site("a"*20)
        self.assertIs(self.connector.ensure_gateway_client, self.original)
        self.installer.install_app.assert_called_once_with("saures_crm", verbose=False, force=False)
        self.assertEqual(self.hooks.after_install[1], self.target)
        with self.assertRaisesRegex(RuntimeError, "site exists"):
            ops.init_site("a"*20)
        self.installer._new_site.assert_called_once()
        self.original.assert_not_called()

    def test_contract_drift_stops_before_site_creation(self):
        for obj, field, value in ((self.crm, "__version__", "16.11.0"), (self.frappe, "__version__", "16.67.1"),
                                  (self.hooks, "after_install", []), (self.hooks, "after_migrate", [self.target]*2),
                                  (self.connector, "CLIENT_ID", "other"), (self.frappe, "conf", {"mcp_gateway_url": ""}),
                                  (self.frappe.local, "site", "other")):
            with self.subTest(field=field), patch.object(obj, field, value), self.assertRaises(RuntimeError):
                ops.init_site("a"*20)
        self.installer._new_site.assert_not_called()
        self.assertIs(self.connector.ensure_gateway_client, self.original)

    def test_hook_restored_after_missing_duplicate_misdirected_or_failed_install(self):
        for calls, app in ((0, "crm"), (2, "crm"), (1, "frappe"), (1, "crm")):
            self.frappe.flags.in_install = app
            with self.subTest(calls=calls, app=app), self.assertRaises(RuntimeError), ops.fresh_crm_install(self.frappe):
                for _ in range(calls):
                    self.connector.ensure_gateway_client()
                if app == "crm" and calls == 1:
                    raise RuntimeError("install failed")
            self.assertIs(self.connector.ensure_gateway_client, self.original)
        self.original.assert_not_called()

    def test_registration_blocks_init_without_deletion(self):
        self.db.execute("INSERT INTO `tabOAuth Client` (name) VALUES ('mcp-gateway')")
        with self.assertRaisesRegex(RuntimeError, "registration"):
            ops.init_site("a"*20)
        self.installer.install_app.assert_not_called()
        self.assertIs(self.connector.ensure_gateway_client, self.original)
        self.assertEqual(self.db.execute("SELECT name FROM `tabOAuth Client`").fetchall(), [("mcp-gateway",)])

    def test_restore_refuses_gateway_before_queue_changes(self):
        config = json.dumps({"saures_catalog_test_mode": 1, "saures_local_owner": "a"*64}).encode()
        payload = BytesIO()
        with tarfile.open(fileobj=payload, mode="w") as tar:
            for name, data in zip(ops.NAMES, (config, b"synthetic", bytes(10240), bytes(10240))):
                entry = tarfile.TarInfo(name)
                entry.size = len(data)
                tar.addfile(entry, BytesIO(data))
        payload.seek(0)

        def restore(**kwargs):
            self.db.execute("INSERT INTO `tabOAuth Client` (name, redirect_uris) VALUES (?, ?)",
                            ("other", "https://mcp.bom.frappe.cloud/site/callback"))

        with patch.dict("sys.modules", {"frappe.commands.site": SimpleNamespace(_restore=restore)}), \
                patch("sys.stdin", SimpleNamespace(buffer=payload)), self.assertRaisesRegex(RuntimeError, "registration"):
            ops.restore()
        self.scheduler.toggle_scheduler.assert_called_once_with(False)  # fresh init only
        self.frappe.db.commit.assert_called_once_with()
        self.assertEqual(self.db.execute("SELECT name FROM `tabOAuth Client`").fetchall(), [("other",)])


class FrameworkPatch(unittest.TestCase):
    def test_pin_drift_stops_build(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            project = root / "pyproject.toml"
            pins = '    "orjson~=3.11.5",\n    "psycopg2-binary~=2.9.11",\n    "plutoprint~=0.23.0; linux",\n    "pypdf==6.21.4",\n'
            for entries in ("", pins.replace("6.21.4", "7.0.0"), pins.replace("3.11.5", "3.12.0"),
                            pins.replace("2.9.11", "2.9.12"), pins.replace("0.23.0", "0.23.1"), pins + pins):
                project.write_text(entries)
                with self.assertRaisesRegex(RuntimeError, "Framework dependencies"):
                    runtime.use_stdlib(root / "frappe")
                self.assertEqual(project.read_text(), entries)


if __name__ == "__main__":
    unittest.main()
