"""Offline checks for the B01 connector probes. All reports and SQL are in memory."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import runpy
import sqlite3
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
PROFILE = HERE.parents[1] / "SAURES-CRM-frappe"
CHECK = HERE / "e1-connector-check.py"
HTTP = runpy.run_path(str(HERE / "e1-connector-http.py"))
import ops


class Connector(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE "tabOAuth Client" '
                        '(name, app_name, default_redirect_uri, redirect_uris, scopes, skip_authorization)')
        raw = runpy.run_path(str(PROFILE / "app/saures_crm/saures_crm/hooks.py"))
        # Frappe accumulates each dotted hook as a list when merging installed apps.
        self.methods = {k: [v] for k, v in raw["override_whitelisted_methods"].items()}
        self.client = [raw["doc_events"]["OAuth Client"]["validate"]]
        self.hooks = dict(override_whitelisted_methods=self.methods,
                          doc_events={"OAuth Client": {"validate": self.client}},
                          before_request=raw["before_request"], before_migrate=[raw["before_migrate"]],
                          after_install=["crm.api.connector.ensure_gateway_client", raw["after_install"]],
                          after_migrate=["crm.api.connector.ensure_gateway_client", raw["after_migrate"]])
        conf = dict(ops.SAFETY, saures_b01=1, pause_scheduler=0, disable_scheduler=0,
                    saures_telephony_network=0, db_host="db", saures_local_owner="synthetic",
                    redis_queue="redis://redis-queue:6379", redis_cache="redis://redis-cache:6379")
        self.frappe = NS(local=NS(site=ops.SITE), conf=conf, get_hooks=self.hooks.get,
                         get_installed_apps=lambda: ["frappe", "crm", "saures_crm"],
                         init=Mock(), connect=Mock(), destroy=Mock(),
                         db=NS(sql=lambda q, args: self.db.execute(q.replace("%s", "?"), args).fetchall(),
                               rollback=Mock()))
        image = "sha256:" + "b" * 64
        services = ("backend", "frontend", "worker", "scheduler", "websocket", "db", "redis-cache", "redis-queue")
        self.docs = {
            "build.json": dict(revision=HTTP["REVISION"], tree=HTTP["TREE"],
                               local_build=dict(image=image, network="none", pip_check=True,
                                                tests=dict(passed=1, skipped=0))),
            "site.json": dict(image=image, project="saures-frappe-" + "a" * 12,
                              containers={k: str(i) * 64 for i, k in enumerate(services)}),
        }

    def probe(self, expected=0):
        output = StringIO()
        with patch.dict(sys.modules, frappe=self.frappe), patch.object(sys, "path", sys.path.copy()), \
                patch.object(ops, "owner", return_value="synthetic"), patch("os.chdir"), \
                patch("socket.gethostname", return_value="0" * 12), redirect_stdout(output), \
                self.assertRaises(SystemExit) as exit_code:
            runpy.run_path(str(CHECK), run_name="__main__")
        self.assertEqual(exit_code.exception.code, expected)
        self.docs["connector.json"] = json.loads(output.getvalue())
        return self.docs["connector.json"]

    def preflight(self, reject=None):
        def checked(path):
            return NS(is_file=lambda: True, stat=lambda: NS(st_size=123),
                      read_bytes=lambda: json.dumps(self.docs[path.name]).encode())

        with patch.object(HTTP["local"], "checked", checked):
            if reject:
                with self.assertRaisesRegex(HTTP["Refused"], reject):
                    HTTP["preflight"](HERE)
            else:
                HTTP["preflight"](HERE)

    def test_clean_and_historical(self):
        report = self.probe()
        self.assertEqual(set(report["hooks"]["denial_overrides"]), HTTP["DENIALS"])
        self.assertEqual(len(HTTP["DENIALS"]), 8)
        self.preflight()
        del report["gateway_configured"]
        self.preflight("gateway absence")

    def test_probe_must_be_fresh_when_last_response_arrives(self):
        check = HTTP["check"]
        for finish in (1120, 1121, 999):
            now = [1000]

            def answer(name, cert, pin):
                if name == list(HTTP["ROUTES"])[-1]:
                    now[0] = finish
                return 200 if name == "ping" else 403

            with self.subTest(finish=finish), patch.dict(check.__globals__,
                    preflight=lambda folder: ("image", 1000, "cert"), public_pin=lambda cert: "pin",
                    request=answer, time=NS(time=lambda: now[0])):
                if finish == 1120:
                    self.assertEqual(len(check(HERE)["status"]), len(HTTP["ROUTES"]))
                else:
                    with self.assertRaisesRegex(HTTP["Refused"], "stale probe"):
                        check(HERE)

    def test_lifecycle_requires_exact_handlers(self):
        for event in ("after_install", "after_migrate"):
            upstream, local = self.hooks[event]
            for invalid in ([], [upstream], [local], [upstream, upstream, local],
                            [upstream, local, local], [upstream, "saures_crm.other." + event],
                            [upstream, "saures_crm.install.after_other"], [local, upstream]):
                with self.subTest(event=event, handlers=invalid), patch.dict(self.hooks, {event: invalid}):
                    self.probe(1)
                    self.preflight("lifecycle")

    def test_lifecycle_evidence_must_be_complete(self):
        for event in ("after_install", "after_migrate"):
            for key, invalid in (("saures_handlers", True), ("gateway_registrations", 1.0),
                                 ("ordered", 1), ("ordered", False), ("ordered", None)):
                with self.subTest(event=event, field=key, bad=invalid):
                    hooks = self.probe()["hooks"][event]
                    if invalid is None:
                        hooks.pop(key, None)
                    else:
                        hooks[key] = invalid
                    self.preflight("lifecycle")

    def test_lifecycle_preserves_unrelated_handlers(self):
        for event in ("after_install", "after_migrate"):
            upstream, local = self.hooks[event]
            self.hooks[event] = ["crm.install.setup", upstream, "frappe.search.index", local]
        self.probe()
        self.preflight()

    def test_config_presence_regardless_of_value(self):
        for value in ("", None, "synthetic-url"):
            self.frappe.conf["mcp_gateway_url"] = value
            with self.assertRaises(RuntimeError):
                ops.require_no_gateway(self.frappe)
            report = self.probe(1)
            self.assertTrue(report["gateway_configured"] and report["gateway_observed"])
            self.assertNotIn("synthetic-url", json.dumps(report))
            report["gateway_observed"] = False
            self.preflight("gateway absence")

    def test_domain_in_either_uri_column(self):
        for urls in (("https://mcp.bom.frappe.cloud/other", ""),
                     ("", "https://example.invalid/\nhttps://MCP.BOM.FRAPPE.CLOUD/custom")):
            self.db.execute('DELETE FROM "tabOAuth Client"')
            self.db.execute('INSERT INTO "tabOAuth Client" (default_redirect_uri, redirect_uris) VALUES (?, ?)', urls)
            with self.assertRaises(RuntimeError):
                ops.require_no_gateway(self.frappe)
            self.assertEqual(self.probe(1)["counts"]["gateway_indicators"], 1)
            self.preflight("gateway absence")

    def test_unrelated_client_is_only_a_fresh_site_failure(self):
        self.db.execute('INSERT INTO "tabOAuth Client" (name) VALUES (?)', ("analytics",))
        ops.require_no_gateway(self.frappe)
        self.assertFalse(self.probe()["gateway_observed"])
        self.preflight("zero OAuth clients")

    def test_wrong_or_duplicate_deny(self):
        for method in HTTP["DENIALS"]:
            for invalid in ([], ["other.handler"], self.methods[method] * 2):
                with self.subTest(method=method, invalid=invalid), patch.dict(self.methods, {method: invalid}):
                    self.assertIs(self.probe(1)["hooks"]["denial_overrides"][method], False)
                    self.preflight("gateway hooks")

    def test_required_guards(self):
        for group in (self.hooks["before_request"], self.hooks["before_migrate"], self.client):
            previous = group[:]
            group[:] = ["other.handler"]
            self.probe(1)
            self.preflight("gateway hooks")
            group[:] = previous


if __name__ == "__main__":
    unittest.main()
