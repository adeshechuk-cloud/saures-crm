"""Frappe RPC boundary: local uploaded bytes, explicit synthetic site, atomic writes."""
from __future__ import annotations

import base64
import binascii
import hmac
import json
from uuid import uuid4
from ..counterparty.api import internal_write, require_permission, CREATION_RECEIPT
import re
import frappe
from frappe.utils import now_datetime
from .parser import CatalogValidationError, MAX_BYTES, parse_catalog
from .planner import FIELDS, ORIGINS, PRICE_AT, SKU, build_plan, normalize

from ..counterparty.install import SYNTHETIC_SITE as SITE, synthetic_site


def _gate(write: bool = False) -> str:
    if not synthetic_site(frappe.local.site, frappe.conf):
        frappe.throw("Catalog import is limited to the explicit SAURES synthetic test site", frappe.PermissionError)
    user = frappe.session.user
    if user == "Guest" or "System Manager" not in frappe.get_roles(user):
        frappe.throw("System Manager only", frappe.PermissionError)
    for permission in (("read", "create", "write") if write else ("read",)):
        if not frappe.has_permission("CRM Product", permission, user=user):
            frappe.throw("CRM Product permission required", frappe.PermissionError)
    if write and not frappe.get_meta("CRM Product").has_field(ORIGINS):
        frappe.throw("Migrate the catalog schema before writing prices", frappe.ValidationError)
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
    skus = {row.vendor_code for row in catalog.offers if row.vendor_code}
    if skus:
        for entry in frappe.get_list("CRM Product", filters={SKU: ["in", sorted(skus)]},
                                     fields=["product_code"], limit_page_length=0):
            if entry.product_code not in codes:
                codes.append(entry.product_code)
    codes.sort()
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
    catalog = parse_catalog(_raw(content_base64), source, partial=True)
    if not all(o.name.startswith("DEMO-") for o in catalog.offers):
        from dataclasses import replace
        catalog = replace(catalog, preview_only=True)
    if price_confirmation_sha256 is not None:
        if source not in ("xlsx", "json"):
            raise CatalogValidationError("Only a dealer price list may set prices")
        # Currency is explicit and no FX conversion is attempted. Unknown site
        # currency fails closed rather than putting RUB into a foreign rate field.
        if frappe.defaults.get_global_default("currency") != "RUB":
            raise CatalogValidationError("Site currency must be explicitly configured as RUB before approving prices")
    if lock:
        # ponytail: serialize catalog imports on the existing DocType row, even for new SKUs.
        frappe.db.get_value("DocType", "CRM Product", "name", for_update=True)
    return build_plan(catalog, _existing(catalog, lock), actor,
                      None if catalog.preview_only else price_confirmation_sha256, partial=True)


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
        if plan.catalog.preview_only:
            frappe.throw("Review-only source", frappe.PermissionError)
        if not hmac.compare_digest(preview_sha256, plan.preview_sha256):
            frappe.throw("Catalog preview changed; preview again", frappe.ValidationError)
        snapshots = []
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
                doc.reload()
                after = snapshot(doc)
                if ORIGINS in fields and after[ORIGINS] != fields[ORIGINS]:
                    raise CatalogValidationError("Price origins were not persisted")
                snapshots.append({"before": change.before, "after": after})
        finally:
            frappe.flags.saures_catalog_import = old_context
        # No manual commits: the Frappe POST transaction owns commit/rollback.
        # A concurrent unique collision or any save failure aborts all writes.
        operation = None
        if snapshots:
            operation = record_batch(plan.preview_sha256, {"source": source, "sha256": plan.catalog.sha256,
                                                            "rows": snapshots})
        return {**plan.public(), "applied": True, "operation_id": operation}
    except CatalogValidationError as exc:
        _bad(exc)

def snapshot(doc):
    return normalize({key: doc.get(key) for key in FIELDS})


def record_batch(digest, batch):
    require_permission(CREATION_RECEIPT, "create")
    operation = str(uuid4())
    with internal_write("saures_creation"):
        frappe.get_doc({"doctype": CREATION_RECEIPT, "request_id": operation, "intent_hash": digest,
                        "target_doctype": "CRM Product", "target_name": batch["rows"][0]["after"]["name"],
                        "custom_saures_batch": json.dumps(batch, ensure_ascii=False)}).insert()
    return operation


@frappe.whitelist(methods=["POST"])
def rollback_import(operation_id: str):
    actor = _gate(write=True)
    frappe.db.get_value("DocType", "CRM Product", "name", for_update=True)
    receipt = frappe.get_doc(CREATION_RECEIPT, operation_id, for_update=True)
    receipt.check_permission("read")
    if receipt.owner != actor or receipt.target_doctype != "CRM Product" or not receipt.custom_saures_batch:
        frappe.throw("Invalid operation", frappe.PermissionError)
    batch = json.loads(receipt.custom_saures_batch)
    if "rollback" in batch:
        frappe.throw("Invalid operation", frappe.ValidationError)
    conflicts, records = [], []
    for row in batch["rows"]:
        after = row["after"]
        doc = frappe.get_doc("CRM Product", after["name"], for_update=True)
        doc.check_permission("write")
        # Receipts created before per-column origins have no overrides.
        if snapshot(doc) != {ORIGINS: "", **after} or frappe.db.get_value("CRM Products", {"product_code": doc.name}, "name", for_update=True):
            conflicts.append(doc.name)
        records.append((doc, row["before"]))
    if conflicts:
        return {"rolled_back": False, "conflicts": conflicts}
    rows = []
    with internal_write("saures_catalog_import"):
        for doc, before in records:
            previous = snapshot(doc)
            if before:
                doc.update({key: value for key, value in before.items() if key not in ("name", "modified")})
            else:
                doc.disabled = 1
            doc.save()
            doc.reload()
            rows.append({"before": previous, "after": snapshot(doc)})
    confirmation = record_batch(receipt.intent_hash, {"rollback": operation_id, "rows": rows})
    return {"rolled_back": True, "operation_id": confirmation}
