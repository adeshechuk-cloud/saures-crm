"""Limit diagnostics for integration requests and preserve only field names in change history."""
from functools import wraps
import json

import frappe


INTEGRATIONS = {
    "Saures Messenger Account", "Saures Messenger Dialog", "Saures Messenger Message",
    "Saures Telephony Settings", "Saures Speech Operation", "Saures Qualification Request",
}


def post(fn):
    @wraps(fn)
    def protected(*args, **kwargs):
        if not getattr(frappe.local, "request", None):
            return fn(*args, **kwargs)
        # Frappe has already copied the arguments for dispatch. Its logging filter
        # and error snapshot read form_dict again, including nested request values.
        frappe.local.form_dict = frappe._dict(cmd=fn.__module__ + "." + fn.__name__)
        try:
            return fn(*args, **kwargs)
        except (frappe.PermissionError, frappe.ValidationError, frappe.DoesNotExistError):
            raise
        except Exception:
            frappe.logger("saures_integrations").error("Integration request failed: %s", fn.__name__)
            raise frappe.ValidationError("Ошибка обработки запроса интеграции") from None

    return frappe.whitelist(methods=["POST"])(protected)


def _managed(doctype, name):
    if doctype in INTEGRATIONS:
        return True
    if doctype == "CRM Call Log":
        return bool(name and name.startswith("WC-"))
    if doctype == "Email Account":
        return bool(frappe.db.get_value(doctype, name, "saures_responsible"))
    if doctype in ("Communication", "Email Queue", "File"):
        from .mail import managed
        return bool(managed(frappe.get_doc(doctype, name)))
    return False


def redact_version(doc, method=None):
    if not _managed(doc.ref_doctype, doc.docname):
        return
    delta = json.loads(doc.data)
    # Keep the existing history format used by the call card and Frappe.
    changes = [[field, None, None] for field, _, _ in delta.get("changed", [])]
    data = {"changed": changes, "added": [], "removed": [], "row_changed": []}
    for key in ("added", "removed"):
        data[key] = [[field, {}] for field, _ in delta.get(key, [])]
    for field, _, index, items in delta.get("row_changed", []):
        data["row_changed"].append([field, "", index, [[key, None, None] for key, _, _ in items]])
    doc.data = json.dumps(data)
