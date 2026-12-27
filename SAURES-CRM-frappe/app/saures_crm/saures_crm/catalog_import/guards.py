"""Protect managed provenance on native document save paths."""
from decimal import Decimal
from .planner import SOURCE_ID, SKU, CATEGORY_ID, CATEGORY, SOURCE, REVISION, SNAPSHOT, SOURCE_DATE, PRICE_HASH, PRICE_CURRENCY, PRICE_ACTOR, PRICE_AT, decimal_string

from .planner import EXTRA, MASK, DISCONTINUED

_FIELDS = (*EXTRA, SOURCE_ID, SKU, CATEGORY_ID, CATEGORY, SOURCE, REVISION, SNAPSHOT, SOURCE_DATE, PRICE_HASH, PRICE_CURRENCY, PRICE_ACTOR, PRICE_AT)


def guard_product(doc, method=None):
    import frappe
    # Request-local flag is set by the guarded RPC, not accepted from document JSON.
    if frappe.flags.get("saures_catalog_import") is True:
        return
    before = doc.get_doc_before_save()
    managed = bool(doc.get(SOURCE_ID) or before and before.get(SOURCE_ID))
    if doc.is_new() and str(doc.get("product_code") or "").startswith("SAURES:"):
        frappe.throw("SAURES technical product keys are reserved for catalog import", frappe.ValidationError)
    if any((doc.get(field) or "") != ((before.get(field) or "") if before else "") for field in _FIELDS):
        frappe.throw("Catalog provenance is import-managed", frappe.PermissionError)
    if managed:
        if before is None or doc.product_code != before.product_code or Decimal(decimal_string(doc.get("standard_rate")) or "0") != Decimal(decimal_string(before.get("standard_rate")) or "0"):
            frappe.throw("Managed product code and rate require an approved catalog import", frappe.ValidationError)
        if not doc.get("disabled") and (not doc.get(PRICE_HASH) or doc.get(MASK) == "0000000" or doc.get(DISCONTINUED)):
            frappe.throw("Unconfirmed import price: product cannot be enabled", frappe.ValidationError)


def guard_product_delete(doc, method=None):
    import frappe
    from saures_crm.counterparty.identity import protected_identity
    if protected_identity("CRM Product", doc, doc.name):
        frappe.throw("Managed SAURES products cannot be deleted", frappe.PermissionError)
