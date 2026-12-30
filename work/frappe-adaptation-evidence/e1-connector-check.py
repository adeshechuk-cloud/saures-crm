"""Read-only E0-33 observation. Run as frappe inside the verified synthetic B01 backend.

env/bin/python -I -B - < e1-connector-check.py
Exit 1 for a gateway indicator or a changed hook contract, 2 for an incomplete probe.
No OAuth flow is exercised.
"""
import json
import os
import socket
import sys
import time

SITE = "saures-test.localhost"
CLIENT = "mcp-gateway"
CONNECTOR = "crm.api.connector."
CALLBACK = "https://mcp.bom.frappe.cloud/site/callback"
GATEWAY_HOST = "%mcp.bom.frappe.cloud%"
METHODS = ("return_to_connector", "continue_to_connector")
OAUTH = ("authorize", "approve", "get_token", "register_client", "openid_profile", "introspect_token")


def installed(handlers, target):
    return isinstance(handlers, (list, tuple)) and handlers.count("saures_crm.gateway." + target) == 1


def inspect_site(frappe):
    apps = frappe.get_installed_apps()
    if not {"frappe", "crm", "saures_crm"} <= set(apps):
        raise ValueError("Unexpected application profile")
    overrides = frappe.get_hooks("override_whitelisted_methods")
    if not isinstance(overrides, dict):
        raise ValueError("Missing effective method hooks")
    hooks = {}
    for name in ("after_install", "after_migrate"):
        methods = frappe.get_hooks(name)
        if not isinstance(methods, (list, tuple)) or not all(isinstance(m, str) for m in methods):
            raise ValueError("Invalid lifecycle hooks")
        # Observe hook names only. Never invoke the upstream registration.
        upstream = CONNECTOR + "ensure_gateway_client"
        selected = [m for m in methods if m == upstream or m.startswith("saures_crm.")]
        hooks[name] = {
            "gateway_registrations": methods.count(upstream),
            "saures_handlers": sum(m.startswith("saures_crm.") for m in methods),
            "ordered": selected == [upstream, "saures_crm.install." + name],
        }
    hooks["override_counts"] = {}
    hooks["denial_overrides"] = {}
    for prefix, methods in ((CONNECTOR, METHODS), ("frappe.integrations.oauth2.", OAUTH)):
        for method in methods:
            handlers = overrides.get(prefix + method, [])
            if not isinstance(handlers, (list, tuple)):
                raise ValueError("Invalid effective method hooks")
            if prefix == CONNECTOR:
                hooks["override_counts"][method] = len(handlers)
            hooks["denial_overrides"][prefix + method] = tuple(handlers) == ("saures_crm.gateway.deny",)
    client = frappe.get_hooks("doc_events").get("OAuth Client", {})
    hooks["guards"] = {
        "before_request": installed(frappe.get_hooks("before_request"), "guard"),
        "before_migrate": installed(frappe.get_hooks("before_migrate"), "protect_migration"),
        "oauth_client_validate": installed(client.get("validate"), "reject_gateway_client"),
    }
    # Aggregate in MariaDB. No documents, user details, secrets or grants are loaded.
    row, = frappe.db.sql("""
        SELECT COUNT(*),
               COUNT(CASE WHEN name=%s THEN 1 END),
               COUNT(CASE WHEN name=%s AND scopes='all' THEN 1 END),
               COUNT(CASE WHEN name=%s AND skip_authorization=1 THEN 1 END),
               COUNT(CASE WHEN name=%s AND redirect_uris=%s AND default_redirect_uri=%s THEN 1 END),
               COUNT(CASE WHEN name=%s OR app_name=%s OR default_redirect_uri LIKE %s
                               OR redirect_uris LIKE %s THEN 1 END)
        FROM `tabOAuth Client`
    """, (CLIENT, CLIENT, CLIENT, CLIENT, CALLBACK, CALLBACK, CLIENT, "ChatGPT and Claude",
          GATEWAY_HOST, GATEWAY_HOST))
    fields = ("total", "gateway_id", "gateway_all_scopes", "gateway_skip_authorization",
              "gateway_default_callback", "gateway_indicators")
    if len(row) != len(fields) or any(type(x) is not int or x < 0 or x > row[0] for x in row):
        raise ValueError("Invalid aggregate result")
    counts = dict(zip(fields, row))
    configured = "mcp_gateway_url" in frappe.conf
    return {"scope": "synthetic B01 OAuth Client metadata and effective hooks", "hooks": hooks,
            "counts": counts, "gateway_configured": configured,
            "gateway_observed": configured or counts["gateway_indicators"] > 0,
            "authorization_tested": False, "security_verdict": None}


def probe():
    sys.path.insert(0, "/opt/saures")
    import ops
    if ops.SITE != SITE:
        raise ValueError("Require B01")
    import frappe
    os.chdir(ops.SITES)
    frappe.init(SITE)
    try:
        expected = dict(ops.SAFETY, saures_b01=1, pause_scheduler=0, disable_scheduler=0,
                        saures_telephony_network=0, db_host="db",
                        redis_queue="redis://redis-queue:6379", redis_cache="redis://redis-cache:6379")
        if (frappe.local.site != SITE or frappe.conf.get("saures_qualification")
                or frappe.conf.get("saures_local_owner") != ops.owner()
                or any(frappe.conf.get(k) != v for k, v in expected.items())):
            raise ValueError("Require isolated synthetic B01")
        frappe.connect()
        try:
            result = inspect_site(frappe)
            result.update(backend=socket.gethostname(), observed_at=int(time.time()))
            return result
        finally:
            frappe.db.rollback()
    finally:
        frappe.destroy()


if __name__ == "__main__":
    try:
        result = probe()
    except Exception as exc:
        print(json.dumps({"probe_failed": type(exc).__name__, "security_verdict": None}))
        raise SystemExit(2) from None
    print(json.dumps(result, sort_keys=True))
    blocked = result["gateway_observed"] or not all(
        all(result["hooks"][group].values()) for group in ("denial_overrides", "guards"))
    lifecycle = all(result["hooks"][name]["ordered"] for name in ("after_install", "after_migrate"))
    raise SystemExit(int(blocked or not lifecycle))
