"""Guarded native conversion override and exact receipt, without implicit dedup/merge."""
from __future__ import annotations
import hmac
import json
from hashlib import sha256
from ..pipelines import KEY, first_stage, default_pipeline
from ..fields import accepted_values
from ..catalog_import.line_policy import TYPE, PRICE_HASH
import frappe
from .api import CP, RECEIPT, SauresConflict, deal_fields, get_cp, internal_write, native_match, require_permission, site_gate, valid_status
from .install import LINK
from .validation import intent_hash, native_deal_patch


def converted_products(lead):
    """Copy the agreed terms, never child identifiers or derived amounts."""
    fields = ("product_code", "product_name", "qty", "rate", "discount_percentage", TYPE, PRICE_HASH)
    return [{key: row.get(key) for key in fields} for row in lead.get("products") or []]


def _status(doctype, types):
    rows=frappe.get_list(doctype, filters={"type":["in",list(types)]}, fields=["name"], order_by="position asc, name asc", limit_page_length=1)
    if not rows:
        frappe.throw("No eligible configured pipeline status",frappe.ValidationError)
    return rows[0].name


@frappe.whitelist(methods=["POST"])
def convert_to_deal(lead: str, doc: dict | None = None, deal: dict | str | None = None, existing_contact: str | None = None, existing_organization: str | None = None, if_converted: str = "Fail", pipeline: str | None = None, extra_values: dict | None = None):
    actor=site_gate(True); require_permission("CRM Deal","create")
    if doc is not None or if_converted not in ("Fail","Return Existing"):
        frappe.throw("Unsupported conversion option",frappe.ValidationError)
    source=frappe.get_doc("CRM Lead",lead,for_update=True)
    source.check_permission("write")
    if not source.get(LINK) or not source.lead_owner:
        frappe.throw("Lead lacks explicit counterparty/owner",SauresConflict)
    cp=get_cp(source.get(LINK),write=True,lock=True)
    # Native scope may allow managers to see assigned staff; convert only own
    # record or System Manager. Never transfer an existing lead's owner.
    if source.lead_owner!=actor and "System Manager" not in frappe.get_roles(actor):
        frappe.throw("Only lead owner or System Manager can convert",frappe.PermissionError)
    if existing_organization and existing_organization!=cp.native_organization:
        frappe.throw("Selected organization differs from current counterparty",SauresConflict)
    linked_contact = source.get("custom_saures_contact") or cp.native_contact
    if linked_contact and existing_contact and existing_contact != linked_contact:
        frappe.throw("Selected contact differs from the lead", SauresConflict)
    contact = linked_contact or existing_contact or None
    if contact: native_match("Contact",contact,cp)
    try:
        requested_status, probability_echo=native_deal_patch(deal,counterparty=cp.name,owner=source.lead_owner,organization=cp.native_organization or None,contact=contact)
    except ValueError as exc:
        frappe.throw(str(exc),frappe.ValidationError)
    rule = frappe.get_doc("Saures Pipeline", source.get(KEY)) if source.get("custom_saures_pipeline") else None
    if requested_status:
        status = valid_status("CRM Deal Status", requested_status)
    elif rule:
        destination = pipeline or rule.target_pipeline or default_pipeline("CRM Deal")
        status = (rule.target_status if destination == rule.target_pipeline else None) or first_stage(
            "CRM Deal", destination)
    else:
        status = _status("CRM Deal Status", ("Open",))
    if pipeline and frappe.db.get_value("CRM Deal Status", status, KEY) != pipeline:
        frappe.throw("Этап принадлежит другой воронке", SauresConflict)
    if probability_echo is not None and probability_echo != (frappe.db.get_value("CRM Deal Status",status,"probability") or 0):
        frappe.throw("Conversion status probability differs from configured stage",SauresConflict)
    signature=intent_hash(source.name,cp.name,source.lead_owner,status,contact,cp.native_organization or None)
    if extra_values:
        signature = sha256(json.dumps([signature, extra_values], sort_keys=True).encode()).hexdigest()
    if frappe.db.exists(RECEIPT,source.name):
        receipt=frappe.get_doc(RECEIPT,source.name,for_update=True); receipt.check_permission("read")
        if if_converted == "Fail":
            frappe.throw("Lead already converted", SauresConflict)
        if receipt.counterparty!=cp.name or receipt.lead_owner!=source.lead_owner or not hmac.compare_digest(str(receipt.signature),signature) or not source.converted:
            frappe.throw("Conversion request differs from the original",SauresConflict)
        previous=frappe.get_doc("CRM Deal",receipt.deal); previous.check_permission("read")
        if previous.lead!=source.name or previous.get(LINK)!=cp.name or previous.deal_owner!=source.lead_owner:
            frappe.throw("Conversion relation changed",SauresConflict)
        if (previous.get("organization") or None) != (cp.native_organization or None) or (
                previous.get("contact") or None) != contact:
            frappe.throw("Conversion contact or organization changed", SauresConflict)
        return previous.name
    if source.converted or frappe.db.exists("CRM Deal",{"lead":source.name}):
        frappe.throw("Lead already converted or inconsistent",SauresConflict)
    if frappe.db.get_value("CRM Lead Status",source.status,"type") not in ("Open","Ongoing","On Hold"):
        frappe.throw("Only an open lead can be converted",SauresConflict)
    end_status = first_stage("CRM Lead", source.get(KEY), ("Won",))
    fields=deal_fields(cp,status,source.lead_owner,contact)
    fields.update(accepted_values("CRM Deal", extra_values))
    fields["lead"]=source.name
    fields["custom_saures_project"] = source.lead_name
    fields["custom_saures_description"] = source.get("custom_saures_need")
    fields["next_step"] = source.get("custom_saures_next_step")
    fields["source"] = source.source
    fields["custom_saures_estimate"] = source.get("custom_saures_estimate")
    fields["currency"] = frappe.db.get_single_value("FCRM Settings", "currency")
    # Native product totals recalculate on insert; copy only actual linked rows.
    fields["products"] = converted_products(source)
    with internal_write("saures_conversion"):
        target=frappe.get_doc(fields).insert()
        with internal_write("saures_history"):
            target.add_comment("Info", f"Конвертация лида {source.name} · {rule.title} [{rule.name}] / "
                               f"{source.status} → {target.get(KEY)} / {status}")
        source.converted=1; source.status=end_status; source.save()
        frappe.get_doc({"doctype":RECEIPT,"lead":source.name,"deal":target.name,"counterparty":cp.name,"signature":signature,"lead_owner":source.lead_owner}).insert()
    # Single Frappe transaction; any insert, save, receipt or native validation
    # failure rolls back. No direct SQL writes or manual commits.
    return target.name
