"""Frappe RPC boundary: local uploaded bytes, explicit synthetic site, atomic writes."""
from __future__ import annotations

import base64
import binascii
import hmac
import re
import frappe
from frappe.utils import now_datetime
from .parser import CatalogValidationError, MAX_BYTES, parse_catalog
from .planner import FIELDS, PRICE_AT, build_plan

SITE = "saures-test.localhost"


def _gate(write: bool = False) -> str:
    if frappe.local.site != SITE or frappe.conf.get("saures_catalog_test_mode") != 1:
        frappe.throw("Catalog import is limited to the explicit SAURES synthetic test site", frappe.PermissionError)
    user = frappe.session.user
    if user == "Guest" or "System Manager" not in frappe.get_roles(user):
        frappe.throw("System Manager only", frappe.PermissionError)
    for permission in (("read", "create", "write") if write else ("read",)):
        if not frappe.has_permission("CRM Product", permission, user=user):
            frappe.throw("CRM Product permission required", frappe.PermissionError)
    return user


def _raw(content_base64: str) -> bytes:
    if not isinstance(content_base64, str) or not 0 < len(content_base64) <= ((MAX_BYTES + 2) // 3) * 4:
        raise CatalogValidationError("Invalid uploaded catalog size")
    try:
        raw = base64.b64decode(content_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise CatalogValidationError("Invalid base64 catalog") from exc
    if base64.b64encode(raw).decode("ascii") != content_base64:
        raise CatalogValidationError("Noncanonical base64 catalog")
    return raw


def _existing(catalog, lock: bool):
    # Permission-aware list query; product code is unique by pinned schema.
    # During apply, resolve and lock actual records in deterministic order.
    codes = [row.product_code for row in catalog.offers]
    result = {}
    for start in range(0, len(codes), 200):
        group = codes[start:start + 200]
        visible = frappe.get_list("CRM Product", filters={"product_code": ["in", group]}, fields=["name", "product_code"], limit_page_length=len(group), order_by="product_code asc")
        for entry in visible:
            doc = frappe.get_doc("CRM Product", entry.name, for_update=lock)
            doc.check_permission("read")
            if lock:
                doc.check_permission("write")
            row = {field: doc.get(field) for field in FIELDS}
            if row["product_code"] in result or row["product_code"] not in group:
                raise CatalogValidationError("Ambiguous product identity")
            result[row["product_code"]] = row
    return result


def _plan(source, content_base64, price_confirmation_sha256, actor, lock):
    if not isinstance(source, str):
        raise CatalogValidationError("Invalid source")
    catalog = parse_catalog(_raw(content_base64), source)
    if price_confirmation_sha256 is not None:
        # Currency is explicit and no FX conversion is attempted. Unknown site
        # currency fails closed rather than putting RUB into a foreign rate field.
        if frappe.defaults.get_global_default("currency") != "RUB":
            raise CatalogValidationError("Site currency must be explicitly configured as RUB before approving prices")
    return build_plan(catalog, _existing(catalog, lock), actor, price_confirmation_sha256)


def _bad(exc):
    frappe.throw(str(exc), frappe.ValidationError)


@frappe.whitelist(methods=["POST"])
def preview_import(source: str, content_base64: str, price_confirmation_sha256: str | None = None):
    actor = _gate()
    try:
        return _plan(source, content_base64, price_confirmation_sha256, actor, False).public()
    except CatalogValidationError as exc:
        _bad(exc)


@frappe.whitelist(methods=["POST"])
def apply_import(source: str, content_base64: str, preview_sha256: str, price_confirmation_sha256: str | None = None):
    actor = _gate(write=True)
    if not isinstance(preview_sha256, str) or re.fullmatch(r"[0-9a-f]{64}", preview_sha256) is None:
        frappe.throw("Invalid preview SHA256", frappe.ValidationError)
    try:
        plan = _plan(source, content_base64, price_confirmation_sha256, actor, True)
        if not hmac.compare_digest(preview_sha256, plan.preview_sha256):
            frappe.throw("Catalog preview changed; preview again", frappe.ValidationError)
        old_context = frappe.flags.get("saures_catalog_import")
        frappe.flags.saures_catalog_import = True
        try:
            for change in plan.changes:
                if not change.fields:
                    continue
                fields = dict(change.fields)
                if change.write_price:
                    fields[PRICE_AT] = now_datetime()
                if change.before is None:
                    doc = frappe.get_doc({"doctype": "CRM Product", **fields})
                    doc.insert()
                else:
                    doc = frappe.get_doc("CRM Product", change.before["name"], for_update=True)
                    doc.update(fields)
                    doc.save()
        finally:
            frappe.flags.saures_catalog_import = old_context
        # No manual commits: the Frappe POST transaction owns commit/rollback.
        # A concurrent unique collision or any save failure aborts all writes.
        return {**plan.public(), "applied": True}
    except CatalogValidationError as exc:
        _bad(exc)
