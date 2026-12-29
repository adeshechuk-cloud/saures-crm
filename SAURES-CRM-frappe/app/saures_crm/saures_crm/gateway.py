"""E0-33. The local CRM profiles do not serve OAuth clients or MCP."""
import re

import frappe

from .counterparty.install import QUALIFICATION_SITE, SYNTHETIC_SITE
from .hooks import override_whitelisted_methods

# Use the app's own mapping even if another app later overrides an RPC.
_BLOCKED = frozenset(method for method, target in override_whitelisted_methods.items()
                     if target == "saures_crm.gateway.deny")
_RPC = re.compile(r"/api/(?:v[12]/)?method/([^/]+)")
_DISCOVERY = ("/.well-known/openid-configuration", "/.well-known/oauth-authorization-server",
              "/.well-known/oauth-protected-resource")
_SITES = (SYNTHETIC_SITE, QUALIFICATION_SITE)


def reject_gateway_client(doc, method=None):
    """Reject inserts and edits matching the same CRM indicators checked by B01."""
    if frappe.local.site not in _SITES:
        return
    if ((doc.get("name") or "").strip().casefold() == "mcp-gateway"
            or (doc.get("app_name") or "").strip().casefold() == "chatgpt and claude"
            or any("mcp.bom.frappe.cloud" in (doc.get(key) or "").casefold()
                   for key in ("default_redirect_uri", "redirect_uris"))):
        raise frappe.PermissionError


def protect_migration():
    """Stop before a migration that would recreate the forbidden OAuth client."""
    if frappe.local.site in _SITES and "crm" in frappe.get_installed_apps():
        if "crm.api.connector.ensure_gateway_client" in frappe.get_hooks("after_migrate", app_name="crm"):
            raise RuntimeError("E0-33: CRM after_migrate would register the gateway")


def guard():
    """Run before Frappe validates bearer credentials or dispatches the request."""
    if frappe.local.site not in _SITES:
        return
    request = frappe.local.request
    if re.match(r"\s*bearer(?:\s|$)", request.headers.get("Authorization", ""), re.IGNORECASE):
        raise frappe.PermissionError
    path = re.sub(r"/{2,}", "/", request.path)
    if path.rstrip("/") == "/api/v2/mcp" or path.startswith(_DISCOVERY):
        raise frappe.PermissionError
    # Legacy cmd is populated before dispatch. For v1 and v2 the method
    # is still in the path, and v1 ignores segments following the name.
    cmd = frappe.local.form_dict.get("cmd")
    rpc = _RPC.match(path)
    if (isinstance(cmd, str) and cmd in _BLOCKED) or (rpc and rpc[1] in _BLOCKED):
        raise frappe.PermissionError


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def deny(**kwargs):
    """Refuse a resolved RPC before its original handler sees any arguments."""
    raise frappe.PermissionError
