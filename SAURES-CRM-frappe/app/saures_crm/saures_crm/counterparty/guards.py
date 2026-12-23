"""Protect canonical references across native resource/import/save paths."""
import frappe
from .api import CP, RECEIPT, get_cp, native_match, site_gate, SauresConflict
from .install import LINK
from .validation import counterparty_data, FIELDS
from .identity import linked_org_name_changed, protected_identity
from saures_crm.catalog_import.planner import SOURCE_ID, PRICE_HASH
from saures_crm.catalog_import.line_policy import index_previous_lines, unchanged_historical_line


def guard_counterparty(doc, method=None):
    if frappe.flags.get("saures_cp_write") is not True:
        frappe.throw("Use the authorized SAURES counterparty operation", frappe.PermissionError)
    site_gate(True)
    try: counterparty_data({key:doc.get(key) or "" for key in FIELDS})
    except ValueError as exc: frappe.throw(str(exc),frappe.ValidationError)
    before=doc.get_doc_before_save()
    if before and (before.kind != doc.kind or any(before.get(field) and before.get(field)!=doc.get(field) for field in ("native_organization","native_contact"))):
        frappe.throw("Counterparty kind and native links are immutable",SauresConflict)
    if not doc.is_new():
        if doc.kind == "Физлицо":
            if doc.native_organization or not doc.native_contact:
                frappe.throw("Invalid physical-person native link",frappe.ValidationError)
            native_match("Contact",doc.native_contact,doc)
        else:
            if not doc.native_organization or doc.native_contact:
                frappe.throw("Invalid organization native link",frappe.ValidationError)
            native_match("CRM Organization",doc.native_organization,doc)


def guard_related(doc, method=None):
    before=doc.get_doc_before_save()
    old=before.get(LINK) if before else None
    if linked_org_name_changed(doc.doctype,before,doc):
        # Lead.organization is native Data rather than a relational Link. An
        # ordinary organization title change would strand its stored value.
        frappe.throw("Linked organization name is immutable; use separate reviewed identity change",SauresConflict)
    if (doc.get(LINK) or "") != (old or "") and frappe.flags.get("saures_cp_write") is not True:
        frappe.throw("Canonical counterparty link is server-managed",frappe.PermissionError)
    if old and old!=doc.get(LINK):
        frappe.throw("Native counterparty link is immutable",SauresConflict)
    if doc.get(LINK): get_cp(doc.get(LINK))


def guard_sales(doc, method=None):
    actor=site_gate(True)
    before=doc.get_doc_before_save()
    cp_id=doc.get(LINK)
    if not cp_id:
        frappe.throw("Select an existing canonical counterparty",frappe.ValidationError)
    cp=get_cp(cp_id,write=True)
    lead=doc.doctype=="CRM Lead"
    owner_field="lead_owner" if lead else "deal_owner"
    conversion=frappe.flags.get("saures_conversion") is True
    if before:
        if before.get(LINK)!=cp_id or before.get(owner_field)!=doc.get(owner_field):
            frappe.throw("Counterparty and owner changes require a separate reviewed process",SauresConflict)
    elif doc.get(owner_field)!=actor and not conversion:
        frappe.throw("Record owner cannot be injected",frappe.PermissionError)
    if lead:
        # Lead's native organization is a text field, never an identity key.
        expected=native_match("CRM Organization",cp.native_organization,cp).organization_name if cp.native_organization else ""
        if (doc.get("organization") or "") != expected:
            frappe.throw("Lead organization must match actual linked counterparty",frappe.ValidationError)
        if not conversion and int(doc.get("converted") or 0) != int(before.get("converted") or 0 if before else 0):
            frappe.throw("Use guarded lead conversion",frappe.PermissionError)
    else:
        if (doc.get("organization") or "") != (cp.native_organization or ""):
            frappe.throw("Deal organization must match counterparty",frappe.ValidationError)
        for contact in {doc.get("contact"),*(item.contact for item in doc.get("contacts") or [])}-{None,""}:
            native_match("Contact",contact,cp)
        if before and (before.get("lead") or "")!=(doc.get("lead") or ""):
            frappe.throw("Deal source lead is immutable",SauresConflict)
        if doc.is_new() and doc.get("lead"):
            if not conversion:
                frappe.throw("Use guarded lead conversion",frappe.PermissionError)
            origin=frappe.get_doc("CRM Lead",doc.lead,for_update=True)
            origin.check_permission("write")
            if origin.get(LINK)!=cp_id or origin.lead_owner!=doc.deal_owner or frappe.db.exists("CRM Deal",{"lead":origin.name}):
                frappe.throw("Conflicting lead conversion",SauresConflict)
    products=doc.get("products") or []
    try:
        previous_products=index_previous_lines(before.get("products") or [] if before else [])
        index_previous_lines(products)  # Reject copied/repeated child identities.
    except ValueError as exc:
        frappe.throw(str(exc),frappe.ValidationError)
    for item in products:
        if item.product_code:
            product=frappe.get_doc("CRM Product",item.product_code)
            product.check_permission("read")
            if int(product.get("disabled") or 0) and not unchanged_historical_line(item,previous_products):
                frappe.throw("Disabled product cannot be added or commercially changed",frappe.ValidationError)
            if product.get(SOURCE_ID) and not product.get(PRICE_HASH):
                frappe.throw("Imported product has no confirmed price",frappe.ValidationError)


def guard_receipt(doc,method=None):
    if frappe.flags.get("saures_conversion") is not True or not doc.is_new():
        frappe.throw("Conversion receipts are append-only and server-managed",frappe.PermissionError)


def block_delete(doc,method=None):
    frappe.throw("SAURES linked records must not be deleted; separate reviewed retention process required",frappe.PermissionError)


def block_related_delete(doc,method=None):
    if doc.get(LINK): block_delete(doc,method)


def receipt_query(user=None):
    user=user or frappe.session.user
    if "System Manager" in frappe.get_roles(user): return ""
    return "`tabSaures Lead Conversion`.`lead_owner`=" + frappe.db.escape(user)


def receipt_permission(doc, ptype, user=None):
    user=user or frappe.session.user
    # The receipt is security-sensitive: do not expose hidden lead IDs merely
    # because the staff member can read the receipt DocType.
    return ptype in ("read","select","create") and ("System Manager" in frappe.get_roles(user) or doc.lead_owner==user)


def guard_identity_rename(doc,method,old,new,merge):
    """Pinned Framework v16.10.0 calls before_rename(old,new,merge).

    Also protect the destination: merging an unlinked native record into a
    linked one, or renaming an unmanaged Product to a reserved technical key,
    would otherwise mutate relations without the normal document guards.
    """
    if protected_identity(doc.doctype,doc,old):
        frappe.throw("SAURES protected identities cannot be renamed or merged",SauresConflict)
    if new and new!=old:
        fields=[SOURCE_ID,"product_code"] if doc.doctype=="CRM Product" else [LINK]
        target=frappe.db.get_value(doc.doctype,new,fields,as_dict=True)
        if protected_identity(doc.doctype,target,new):
            frappe.throw("SAURES protected identities cannot be renamed or merged",SauresConflict)
