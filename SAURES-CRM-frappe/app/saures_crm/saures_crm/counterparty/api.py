"""Authenticated CP operations and native CRM creation; no implicit merges."""
from __future__ import annotations

from contextlib import contextmanager
import frappe
from .install import LINK
from .validation import FIELDS, KINDS, clean, counterparty_data

CP = "Saures Counterparty"
RECEIPT = "Saures Lead Conversion"
ROW_FIELDS = ("name", *FIELDS, "native_organization", "native_contact", "modified")
STAFF = {"System Manager", "Sales Manager", "Sales User"}


class SauresConflict(frappe.ValidationError):
    http_status_code = 409


def site_gate(write=False):
    if frappe.local.site != "saures-test.localhost" or frappe.conf.get("saures_catalog_test_mode") != 1:
        frappe.throw("SAURES operations require designated synthetic site", frappe.PermissionError)
    user = frappe.session.user
    if user == "Guest":
        frappe.throw("Authentication required", frappe.PermissionError)
    roles = set(frappe.get_roles(user))
    if write and not roles.intersection(STAFF):
        frappe.throw("Staff write access required", frappe.PermissionError)
    return user


def permission(dt, ptype):
    return bool(frappe.has_permission(dt, ptype))


def require_permission(dt, ptype):
    if not permission(dt, ptype):
        frappe.throw("Insufficient document permission", frappe.PermissionError)


def parse(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except (ValueError, TypeError) as exc:
        frappe.throw(str(exc), frappe.ValidationError)


def get_cp(name, write=False, lock=False):
    name = parse(clean, name, "counterparty ID", mandatory=True)
    doc = frappe.get_doc(CP, name, for_update=lock)
    doc.check_permission("write" if write else "read")
    return doc


def native_match(dt, name, cp, write=False):
    doc = frappe.get_doc(dt, name)
    doc.check_permission("write" if write else "read")
    if doc.get(LINK) != cp.name:
        frappe.throw("Native relation does not belong to this counterparty", frappe.ValidationError)
    return doc


def row(doc):
    result = {k: doc.get(k) for k in ROW_FIELDS}
    result["modified"] = str(result["modified"])
    return result


@contextmanager
def internal_write(flag):
    previous = frappe.flags.get(flag)
    frappe.flags[flag] = True
    try:
        yield
    finally:
        frappe.flags[flag] = previous


def valid_status(dt, name, create=True):
    status = parse(clean, name, "status", mandatory=True)
    doc = frappe.get_doc(dt, status)
    doc.check_permission("read")
    if create and doc.type not in ("Open", "Ongoing", "On Hold"):
        frappe.throw("A new record must start in a non-terminal status", frappe.ValidationError)
    return status


def native_contact(cp, first_name, last_name="", phone="", email=""):
    require_permission("Contact", "create")
    first_name = parse(clean, first_name, "first name", mandatory=True)
    last_name = parse(clean, last_name, "last name")
    phone = parse(clean, phone, "phone", maximum=32)
    email = parse(clean, email, "email")
    # Validate optional contact inputs with same format, never invent a phone/email.
    parse(counterparty_data, {"display_name":first_name, "kind":KINDS[0], "legal_name":"", "inn":"", "kpp":"", "ogrn":"", "city":"", "phone":phone, "email":email})
    data = {"doctype":"Contact", "first_name":first_name, "last_name":last_name, LINK:cp.name}
    if phone:
        data["phone_nos"] = [{"phone":phone, "is_primary_phone":1}]
    if email:
        data["email_ids"] = [{"email_id":email, "is_primary":1}]
    with internal_write("saures_cp_write"):
        doc = frappe.get_doc(data).insert()
    return doc


def _page(raw):
    if isinstance(raw, bool) or not re_fullmatch_page(str(raw)):
        frappe.throw("Invalid page", frappe.ValidationError)
    return int(raw)


def re_fullmatch_page(s):
    import re
    return re.fullmatch(r"[1-9][0-9]{0,4}", s) is not None


@frappe.whitelist(methods=["GET", "POST"])
def list_counterparties(q: str | None = None, kind: str | None = None, page: int = 1):
    site_gate(); require_permission(CP,"read")
    p = _page(page); q = parse(clean, q or "", "search", maximum=100)
    if kind is not None and kind not in KINDS:
        frappe.throw("Invalid counterparty type", frappe.ValidationError)
    filters = {"kind":kind} if kind else {}
    literal = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    or_filters = [[field,"like",f"%{literal}%"] for field in ("name","display_name","legal_name","inn","phone","email","city")] if q else []
    records = frappe.get_list(CP, fields=list(ROW_FIELDS), filters=filters, or_filters=or_filters, order_by="name asc", limit_start=(p-1)*50, limit_page_length=51)
    return {"rows":[row(doc) for doc in records[:50]], "next_page":p+1 if len(records)>50 else None}


def related(dt, cp, fields):
    if not permission(dt,"read"):
        return []
    return frappe.get_list(dt, filters={LINK:cp.name}, fields=fields, order_by="modified desc, name asc", limit_page_length=50)


def _can_open(dt, name, cp):
    if not name or not permission(dt,"read"):
        return False
    try:
        doc=frappe.get_doc(dt,name)
        return doc.get(LINK)==cp.name and bool(doc.has_permission("read"))
    except (frappe.DoesNotExistError, frappe.PermissionError):
        return False


@frappe.whitelist(methods=["GET", "POST"])
def get_counterparty(name: str):
    site_gate(); cp = get_cp(name)
    writable = bool(cp.has_permission("write") and set(frappe.get_roles()).intersection(STAFF))
    return {"counterparty":row(cp), "contacts":related("Contact",cp,["name","first_name","last_name","email_id","mobile_no","phone"]),
            "leads":related("CRM Lead",cp,["name","lead_name","status"]), "deals":related("CRM Deal",cp,["name","status","deal_value"]), "limit":50,
            "can_open_organization":_can_open("CRM Organization",cp.native_organization,cp), "can_open_contact":_can_open("Contact",cp.native_contact,cp), "can_write":writable, "can_create_lead":writable and permission("CRM Lead","create"), "can_create_deal":writable and permission("CRM Deal","create"), "can_create_contact":writable and permission("Contact","create")}


@frappe.whitelist(methods=["POST"])
def create_counterparty(data: dict | str):
    site_gate(True); require_permission(CP,"create"); data = parse(counterparty_data,data)
    with internal_write("saures_cp_write"):
        cp = frappe.get_doc({"doctype":CP,**data}).insert()
        if cp.kind == KINDS[0]:
            cp.native_contact = native_contact(cp,cp.display_name,phone=cp.phone or "",email=cp.email or "").name
        else:
            require_permission("CRM Organization","create")
            label = cp.legal_name
            # Distinct same-name entities remain distinct. Native organization
            # names are unique; canonical display/legal name remains unchanged.
            if frappe.db.exists("CRM Organization", {"organization_name":label}):
                label = f"{label[:110]} [{cp.name}]"
            org = frappe.get_doc({"doctype":"CRM Organization","organization_name":label,LINK:cp.name}).insert()
            cp.native_organization = org.name
        cp.save()
    return row(cp)


@frappe.whitelist(methods=["POST"])
def update_counterparty(name: str, expected_modified: str, data: dict | str):
    site_gate(True); clean_data = parse(counterparty_data,data); cp = get_cp(name,write=True,lock=True)
    if expected_modified != str(cp.modified):
        frappe.throw("Counterparty changed; refresh", SauresConflict)
    if clean_data["kind"] != cp.kind:
        frappe.throw("Counterparty type is immutable; separate reviewed change required", SauresConflict)
    # Canonical CP data edited; independent native contact/org names are not
    # silently renamed, merged or modified by this operation.
    with internal_write("saures_cp_write"):
        cp.update(clean_data); cp.save()
    return row(cp)


@frappe.whitelist(methods=["POST"])
def create_contact(counterparty: str, first_name: str, last_name: str, phone: str, email: str):
    site_gate(True); cp = get_cp(counterparty,write=True,lock=True)
    doc = native_contact(cp,first_name,last_name,phone,email)
    return {"name":doc.name}


@frappe.whitelist(methods=["POST"])
def create_lead(counterparty: str, first_name: str, status: str):
    actor = site_gate(True); require_permission("CRM Lead","create")
    cp = get_cp(counterparty,write=True,lock=True)
    name = parse(clean,first_name,"lead name",mandatory=True)
    fields={"doctype":"CRM Lead","first_name":name,"status":valid_status("CRM Lead Status",status),"lead_owner":actor,LINK:cp.name}
    if cp.native_organization:
        fields["organization"] = native_match("CRM Organization",cp.native_organization,cp).organization_name
    doc=frappe.get_doc(fields).insert()
    return {"name":doc.name}


def deal_fields(cp,status,actor,contact=None):
    fields={"doctype":"CRM Deal","status":valid_status("CRM Deal Status",status),"deal_owner":actor,LINK:cp.name}
    if cp.native_organization:
        fields["organization"] = native_match("CRM Organization",cp.native_organization,cp).name
    chosen=contact or cp.native_contact
    if chosen:
        c=native_match("Contact",chosen,cp)
        fields["contact"]=c.name
        fields["contacts"]=[{"contact":c.name,"full_name":c.full_name,"email":c.email_id,"mobile_no":c.mobile_no,"phone":c.phone,"is_primary":1}]
    return fields


@frappe.whitelist(methods=["POST"])
def create_deal(counterparty: str, status: str):
    actor = site_gate(True); require_permission("CRM Deal","create")
    cp=get_cp(counterparty,write=True,lock=True)
    doc=frappe.get_doc(deal_fields(cp,status,actor)).insert()
    return {"name":doc.name}
