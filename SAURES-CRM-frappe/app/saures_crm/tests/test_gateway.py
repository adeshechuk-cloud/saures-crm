"""Offline E0-33 checks for the Frappe request and migration hooks."""
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from saures_crm import hooks
from saures_crm.counterparty.install import QUALIFICATION_SITE, SYNTHETIC_SITE


BLOCKED = {
    "crm.api.connector.return_to_connector",
    "crm.api.connector.continue_to_connector",
    "frappe.integrations.oauth2.authorize",
    "frappe.integrations.oauth2.approve",
    "frappe.integrations.oauth2.get_token",
    "frappe.integrations.oauth2.register_client",
    "frappe.integrations.oauth2.openid_profile",
    "frappe.integrations.oauth2.introspect_token",
}
REVOKE = "frappe.integrations.oauth2.revoke_token"
RPC = ("/api/method/", "/api/v1/method/", "/api/v2/method/")


class GatewayPolicy(unittest.TestCase):
    def setUp(self):
        self.frappe = SimpleNamespace(whitelist=lambda **kw: lambda fn: fn,
                                      PermissionError=PermissionError,
                                      local=SimpleNamespace(site=SYNTHETIC_SITE))
        file = Path(__file__).parents[1] / "saures_crm" / "gateway.py"
        spec = importlib.util.spec_from_file_location("saures_crm.gateway", file)
        self.gateway = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"frappe": self.frappe}):
            spec.loader.exec_module(self.gateway)

    def request(self, path, *, cmd=None, auth=None):
        headers = {} if auth is None else {"Authorization": auth}
        self.frappe.local.request = SimpleNamespace(path=path, headers=headers)
        self.frappe.local.form_dict = {} if cmd is None else {"cmd": cmd}
        return self.gateway.guard()

    def test_installed_hooks_and_overrides(self):
        self.assertIn("saures_crm.gateway.guard", hooks.before_request)
        self.assertIn("saures_crm.counterparty.api.guard_qualification_request", hooks.auth_hooks)
        self.assertEqual(hooks.before_migrate, "saures_crm.gateway.protect_migration")
        self.assertNotIn("saures_crm.gateway", hooks.before_install + hooks.after_install)
        self.assertEqual(hooks.doc_events["OAuth Client"], {"validate": "saures_crm.gateway.reject_gateway_client"})
        self.assertEqual({name for name, target in hooks.override_whitelisted_methods.items()
                          if target == "saures_crm.gateway.deny"}, BLOCKED)
        self.assertNotIn(REVOKE, hooks.override_whitelisted_methods)

    def test_rpc_and_legacy_command(self):
        for site in (SYNTHETIC_SITE, QUALIFICATION_SITE):
            self.frappe.local.site = site
            for method in BLOCKED:
                with self.subTest(site=site, method=method):
                    self.assertRaises(PermissionError, self.request, "/", cmd=method)
                    for prefix in RPC:
                        self.assertRaises(PermissionError, self.request, prefix + method)
                    self.assertRaises(PermissionError, self.request, RPC[1] + method + "/extra", cmd="ping")

    def test_discovery_and_mcp(self):
        for path in ("/.well-known/openid-configuration", "/.well-known/oauth-authorization-server",
                     "/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/api/v2/mcp",
                     "/api/v2/mcp", "/api//v2/mcp/"):
            with self.subTest(path=path):
                self.assertRaises(PermissionError, self.request, path)

    def test_deny_and_bearer_never_echo_credentials(self):
        with self.assertRaises(PermissionError) as caught:
            self.gateway.deny(code="synthetic", client_secret="synthetic")
        self.assertEqual(caught.exception.args, ())
        for scheme in ("Bearer ", "beARer ", " Bearer  ", "Bearer\t"):
            with self.assertRaises(PermissionError) as caught:
                self.request("/api/method/ping", auth=scheme + "synthetic")
            self.assertEqual(caught.exception.args, ())

    def test_sessions_internal_calls_and_revocation(self):
        for path in ("/crm", "/api/method/login", "/api/method/ping", "/.well-known/security.txt",
                     "/api/method/crm.api.dashboard.get_dashboard"):
            self.assertIsNone(self.request(path))
        self.assertIsNone(self.request("/api/method/frappe.auth.get_logged_user", auth="token synthetic"))
        self.assertIsNone(self.request("/", cmd=REVOKE))
        for prefix in RPC:
            self.assertIsNone(self.request(prefix + REVOKE, auth="Basic synthetic"))

    def test_gateway_indicators_block_save_only_for_matching_clients(self):
        allowed = dict(name="analytics", app_name="CRM Analytics", scopes="all", skip_authorization=1,
                       redirect_uris="https://analytics.invalid/callback", default_redirect_uri=None)
        callback = "https://MCP.BOM.FRAPPE.CLOUD/site/callback"
        for site in (SYNTHETIC_SITE, QUALIFICATION_SITE):
            self.frappe.local.site = site
            self.assertIsNone(self.gateway.reject_gateway_client(allowed, "validate"))
            for field, value in (("name", "mcp-gateway"), ("app_name", "ChatGPT and Claude"),
                                 ("default_redirect_uri", callback),
                                 ("redirect_uris", allowed["redirect_uris"] + "\n" + callback)):
                doc = {**allowed, field: value}
                with self.subTest(site=site, field=field), self.assertRaises(PermissionError):
                    self.gateway.reject_gateway_client(doc, "validate")
                self.assertEqual(doc, {**allowed, field: value})

    def test_migration_requires_absence_of_registration_on_installed_crm(self):
        def get_hooks(name, app_name):
            self.assertEqual((name, app_name), ("after_migrate", "crm"))
            return callbacks

        self.frappe.get_hooks = get_hooks
        self.frappe.get_installed_apps = lambda: ["frappe", "crm", "saures_crm"]
        callbacks = ["crm.install.after_migrate"]
        self.assertIsNone(self.gateway.protect_migration())
        callbacks.append("crm.api.connector.ensure_gateway_client")
        for site in (SYNTHETIC_SITE, QUALIFICATION_SITE):
            self.frappe.local.site = site
            self.assertRaises(RuntimeError, self.gateway.protect_migration)
        self.frappe.get_installed_apps = lambda: ["frappe"]
        self.assertIsNone(self.gateway.protect_migration())

    def test_request_policy_is_independent_of_site_name(self):
        for site in (SYNTHETIC_SITE, QUALIFICATION_SITE, "other.invalid"):
            with self.subTest(site=site):
                self.frappe.local.site = site
                self.assertIsNone(self.request("/crm"))
                self.assertIsNone(self.request("/api/method/ping"))
                self.assertRaises(PermissionError, self.request, "/api/method/ping", auth="Bearer synthetic")
                for path in ("/api/v2/mcp", "/.well-known/openid-configuration",
                             "/api/method/frappe.integrations.oauth2.authorize"):
                    self.assertRaises(PermissionError, self.request, path)

    def test_site_scope(self):
        self.frappe.local.site = "other.invalid"
        self.frappe.get_installed_apps = lambda: ["frappe", "crm", "saures_crm"]
        self.frappe.get_hooks = lambda name, app_name: ["crm.api.connector.ensure_gateway_client"]
        self.assertRaises(PermissionError, self.request, "/api/v2/mcp", auth="Bearer synthetic")
        self.assertRaises(PermissionError, self.gateway.reject_gateway_client, {"name": "mcp-gateway"})
        self.assertRaises(RuntimeError, self.gateway.protect_migration)
