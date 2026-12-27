"""Protect canonical references across native resource/import/save paths."""
import math

import frappe
from .api import CP, RECEIPT, get_cp, native_match, site_gate, SauresConflict, check_staff
from .install import LINK
from .validation import counterparty_data, FIELDS
from .identity import linked_org_name_changed, protected_identity
from saures_crm.catalog_import.planner import SOURCE_ID, PRICE_HASH
from saures_crm.catalog_import.line_policy import index_previous_lines, unchanged_historical_line, check_price, TYPE


def guard_counterparty(doc, method=None):
    if frappe.flags.get("saures_cp_write") is not True:
        frappe.throw("Use the authorized SAURES counterparty operation", frappe.PermissionError)
    site_gate(True)
    try: counterparty_data({key:doc.get(key) or "" for key in FIELDS})
    except ValueError as exc: frappe.throw(str(exc),frappe.ValidationError)
    before=doc.get_doc_before_save()
    if before and (before.kind != doc.kind or any(before.get(field) and before.get(field)!=doc.get(field) for field in ("native_organization","native_contact"))):
        frappe.throw("Counterparty kind and native links are immutable",SauresConflict)
    if doc.get("primary_contact"):
        native_match("Contact", doc.primary_contact, doc)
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


def guard_sales_identity(doc, method=None):
    frappe.flags.saures_owner_change = None
    actor = site_gate(True)
    before = doc.get_doc_before_save()
    cp_id = doc.get(LINK)
    if not cp_id:
        frappe.throw("Select an existing canonical counterparty", frappe.ValidationError)
    cp = get_cp(cp_id, write=True)
    lead = doc.doctype == "CRM Lead"
    owner_field = "lead_owner" if lead else "deal_owner"
    conversion = frappe.flags.get("saures_conversion") is True
    if before:
        if before.get(LINK) != cp_id:
            frappe.throw("Counterparty is immutable", SauresConflict)
        if before.get(owner_field) != doc.get(owner_field):
            if not {"Sales Manager", "System Manager"}.intersection(frappe.get_roles(actor)):
                frappe.throw("Only a manager can reassign a sales record", frappe.PermissionError)
            doc.check_permission("write")
            if not doc.get(owner_field) or (lead and before.converted) or (not lead and before.lead):
                frappe.throw("A conversion must preserve its owner", SauresConflict)
            check_staff(doc.get(owner_field))
            if frappe.db.get_value(doc.doctype + " Status", before.status, "type") in ("Won", "Lost"):
                frappe.throw("The owner of a closed record is fixed", SauresConflict)
            frappe.flags.saures_owner_change = (doc.doctype, doc.name, doc.get(owner_field))
    elif doc.get(owner_field)!=actor and not conversion:
        frappe.throw("Record owner cannot be injected",frappe.PermissionError)
    if before and lead and before.converted and before.status != doc.status:
        frappe.throw("A converted lead cannot change its stage", SauresConflict)
    if not before and lead:
        if cp.native_organization and not doc.organization:
            doc.organization = native_match("CRM Organization", cp.native_organization, cp).organization_name
        if not doc.get("custom_saures_contact"):
            doc.custom_saures_contact = cp.native_contact or cp.primary_contact
        if not doc.source:
            doc.source = cp.source
    if not before and doc.status and not conversion:
        from .api import valid_status
        valid_status(doc.doctype + " Status", doc.status)


def guard_sales(doc, method=None):
    frappe.flags.saures_owner_change = None
    before=doc.get_doc_before_save()
    cp_id=doc.get(LINK)
    if not cp_id:
        frappe.throw("Select an existing canonical counterparty",frappe.ValidationError)
    cp=get_cp(cp_id,write=True)
    lead=doc.doctype=="CRM Lead"
    conversion=frappe.flags.get("saures_conversion") is True
    origin = None
    if lead:
        contact = doc.get("custom_saures_contact")
        if contact:
            native_match("Contact", contact, cp)
            if cp.native_contact and contact != cp.native_contact:
                frappe.throw("Contact differs from the linked person", SauresConflict)
        if before and before.converted and before.get("custom_saures_contact") != contact:
            frappe.throw("Converted lead contact is immutable", SauresConflict)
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
        if before and before.lead:
            linked = before.contact or cp.native_contact
            if doc.get("custom_saures_estimate") != before.get("custom_saures_estimate"):
                frappe.throw("The original lead estimate is immutable", SauresConflict)
            if linked and (doc.contact != linked or not any(row.contact == linked and row.is_primary
                                                             for row in doc.contacts)):
                frappe.throw("The converted contact must remain primary", SauresConflict)
        if before and (before.get("lead") or "")!=(doc.get("lead") or ""):
            frappe.throw("Deal source lead is immutable",SauresConflict)
        if doc.is_new() and doc.get("lead"):
            if not conversion:
                frappe.throw("Use guarded lead conversion",frappe.PermissionError)
            origin=frappe.get_doc("CRM Lead",doc.lead,for_update=True)
            origin.check_permission("write")
            if origin.get(LINK)!=cp_id or origin.lead_owner!=doc.deal_owner or frappe.db.exists("CRM Deal",{"lead":origin.name}):
                frappe.throw("Conflicting lead conversion",SauresConflict)
            from .conversion import converted_products
            if converted_products(doc) != converted_products(origin):
                frappe.throw("Converted product terms differ from the locked lead", SauresConflict)
    validate_commercial_fields(doc, before, lead)
    products=doc.get("products") or []
    try:
        previous_products=index_previous_lines(before.get("products") or [] if before else [])
        index_previous_lines(products)  # Reject copied/repeated child identities.
    except ValueError as exc:
        frappe.throw(str(exc),frappe.ValidationError)
    currency = frappe.db.get_single_value("FCRM Settings", "currency") if lead and products else doc.get("currency")
    for index, item in enumerate(products):
        if not item.product_code:
            frappe.throw("Select a catalog product", frappe.ValidationError)
        if item.product_code:
            product=frappe.get_doc("CRM Product",item.product_code, for_update=True)
            product.check_permission("read")
            if int(product.get("disabled") or 0) and not unchanged_historical_line(item,previous_products):
                frappe.throw("Disabled product cannot be added or commercially changed",frappe.ValidationError)
            try:
                # Conversion is a new document, but the sale inherits the exact
                # agreed price of the locked source row, even after repricing.
                previous = origin.products[index] if origin else previous_products.get(item.name)
                check_price(item, previous, product, currency)
            except ValueError as exc:
                frappe.throw(str(exc), frappe.ValidationError)
            if product.get(SOURCE_ID) and not product.get(PRICE_HASH):
                frappe.throw("Imported product has no confirmed price",frappe.ValidationError)


def validate_commercial_fields(doc, before, lead):
    # Frappe calculates row amounts before the validate hook. Reject invalid
    # inputs and use its rounded row totals as the only source of the amount.
    products = doc.get("products") or []
    for item in products:
        values = (item.qty, item.rate, item.discount_percentage or 0,
                  item.amount, item.discount_amount, item.net_amount)
        if not all(isinstance(value, (int, float)) and math.isfinite(value) for value in values):
            frappe.throw("Invalid product line values", frappe.ValidationError)
        if item.qty <= 0 or item.rate < 0 or item.rate == 0 and not item.get(PRICE_HASH) or not 0 <= (item.discount_percentage or 0) <= 100:
            frappe.throw("Check quantity, unit price and discount", frappe.ValidationError)
    estimate = doc.get("custom_saures_estimate" if lead else "expected_deal_value") or 0
    if not math.isfinite(estimate) or estimate < 0:
        frappe.throw("Invalid estimate", frappe.ValidationError)
    if lead:
        return
    forecast = doc.get("custom_saures_estimate") or 0
    if not math.isfinite(forecast) or forecast < 0:
        frappe.throw("Invalid lead forecast", frappe.ValidationError)

    status = frappe.db.get_value("CRM Deal Status", doc.status, "type")
    previous = frappe.db.get_value("CRM Deal Status", before.status, "type") if before else None
    terminal = ("Won", "Lost")
    if not before and status in terminal:
        frappe.throw("A new deal must start in an open stage", SauresConflict)
    if previous in terminal:
        fixed = ("status", "closed_date", "lost_reason", "lost_notes", "currency",
                 "deal_owner", "deal_value", "total", "net_total", "exchange_rate")
        if any(doc.get(field) != before.get(field) for field in fixed):
            frappe.throw("Closed deal terms are immutable", SauresConflict)
        fields = ("name", "product_code", "product_name", "qty", "rate", "discount_percentage", TYPE, PRICE_HASH)
        def lines(record):
            return [tuple(row.get(field) for field in fields) for row in record.products]
        if lines(before) != lines(doc):
            frappe.throw("Closed deal items are immutable", SauresConflict)
        return
    if products:
        if doc.currency != frappe.db.get_single_value("FCRM Settings", "currency"):
            frappe.throw("Product prices require the configured CRM currency", frappe.ValidationError)
    if products or (before and before.products):
        doc.deal_value = doc.net_total
    elif doc.deal_value:
        frappe.throw("Use the forecast for estimates without products", frappe.ValidationError)
    if status == "Lost" and not doc.lost_reason:
        frappe.throw("A lost deal requires a reason", frappe.ValidationError)
    if status in terminal:
        doc.closed_date = frappe.utils.nowdate()
    elif doc.closed_date:
        frappe.throw("An open deal cannot have a closing date", frappe.ValidationError)


def guard_assignment(doc, method=None):
    # CRM mirrors ToDo inserts and cancellations directly to the sales owner.
    # Allow native assignments created by the sales controller, but require
    # an owner change to go through the sales document and its Version log.
    before = doc.get_doc_before_save()
    sales = ("CRM Lead", "CRM Deal")
    if doc.reference_type not in sales and not (before and before.reference_type in sales):
        return
    if before and any(before.get(field) != doc.get(field)
                      for field in ("reference_type", "reference_name", "allocated_to")):
        frappe.throw("Use the sales record to change its owner", SauresConflict)
    if doc.status == "Cancelled" and doc.has_value_changed("status"):
        frappe.throw("A sales record requires an owner", SauresConflict)
    if not doc.is_new() or not doc.allocated_to or not doc.reference_name:
        return
    record = frappe.get_doc(doc.reference_type, doc.reference_name, for_update=True)
    field = "lead_owner" if doc.reference_type == "CRM Lead" else "deal_owner"
    if record.get(field) == doc.allocated_to:
        return
    if frappe.flags.get("saures_owner_change") != (record.doctype, record.name, doc.allocated_to):
        frappe.throw("Use the owner field on the sales record", SauresConflict)


def guard_task(doc, method=None):
    from ..tasks import validate_task
    validate_task(doc)


def guard_comment(doc, method=None):
    for item in (doc, doc.get_doc_before_save()):
        if not item or item.reference_doctype not in ("CRM Lead", "CRM Deal"):
            continue
        if item.comment_type == "Info" and (item.content or "").startswith(
                ("Перенос ·", "Смена этапа ·", "Конвертация ·", "Конвертация лида ")):
            if method != "validate" or not frappe.flags.get("saures_history"):
                frappe.throw("История перемещений защищена", frappe.PermissionError)
    if doc.reference_doctype == CP and doc.comment_type == "Comment":
        site_gate(True)
        get_cp(doc.reference_name, write=True)


def guard_creation_receipt(doc, method=None):
    if frappe.flags.get("saures_creation") is not True or not doc.is_new():
        frappe.throw("Creation receipts are server-managed", frappe.PermissionError)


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
