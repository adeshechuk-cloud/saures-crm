"""Authenticated CP operations and native CRM creation; no implicit merges."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
from functools import wraps
from hashlib import sha256
from html import unescape
from inspect import signature
import json
import re

import frappe
from pypika.terms import Criterion
from frappe.core.doctype.comment.comment import get_document_comments
from frappe.desk.form.load import get_versions
from frappe.query_builder.functions import Replace
from frappe.utils import strip_html

from ..integration_log import post
from .install import LINK, QUALIFICATION_SITE, allowed_site, is_qualification
from .archive import ensure_active
from .validation import FIELDS, KINDS, clean, counterparty_data, multiline, request_key

CP = "Saures Counterparty"
RECEIPT = "Saures Lead Conversion"
CREATION_RECEIPT = "Saures Creation Receipt"
CATEGORY = "Saures Counterparty Category"
SOURCE = "CRM Lead Source"
ROW_FIELDS = ("name", *FIELDS, "native_organization", "native_contact", "creation", "owner", "modified")
STAFF = {"System Manager", "Sales Manager", "Sales User"}


class SauresConflict(frappe.ValidationError):
    http_status_code = 409


def guard_qualification_request():
    # Keep native Frappe routes under the same restriction as SAURES RPCs.
    if frappe.local.site == QUALIFICATION_SITE and (
            not is_qualification() or frappe.session.user not in ("Administrator", "Guest")):
        raise frappe.PermissionError


def site_gate(write=False):
    if not allowed_site():
        frappe.throw("SAURES operations require a designated site", frappe.PermissionError)
    user = frappe.session.user
    if user == "Guest" or (is_qualification() and user != "Administrator"):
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
    ensure_active(CP, name, lock=lock)
    doc.check_permission("write" if write else "read")
    return doc


def native_match(dt, name, cp, write=False):
    name = parse(clean, name, "native ID", mandatory=True)
    doc = frappe.get_doc(dt, name)
    doc.check_permission("write" if write else "read")
    if doc.get(LINK) != cp.name or (dt == "Contact" and cp.native_contact and cp.native_contact != doc.name):
        frappe.throw("Native relation does not belong to this counterparty", frappe.ValidationError)
    return doc


def row(doc):
    result = {k: doc.get(k) for k in ROW_FIELDS}
    result["creation"] = str(result["creation"])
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


def create_once(doctype):
    """Bind a retry to the actor, operation and input within the insert transaction."""
    def decorate(fn):
        params = signature(fn)

        @wraps(fn)
        def execute(*args, **kwargs):
            actor = site_gate(True)
            bound = params.bind(*args, **kwargs)
            bound.apply_defaults()
            payload = dict(bound.arguments)
            key = payload.pop("request_id")
            # Preserve existing receipt digests for callers predating custom fields.
            for field in ("extra_values", "contact_values", "pipeline"):
                if payload.get(field) is None:
                    payload.pop(field, None)
            # Older callers of the original creation methods predate request IDs.
            if key is None and doctype not in ("CRM Task", "Comment"):
                return fn(*args, **kwargs)
            key = parse(request_key, key)
            if doctype == CP:
                payload["data"] = parse(counterparty_data, payload["data"])
                payload.pop("confirm_duplicates")
            intent = json.dumps([actor, doctype, payload], sort_keys=True)
            digest = sha256(intent.encode()).hexdigest()
            require_permission(CREATION_RECEIPT, "create")
            # Lock an existing row before looking for a possibly absent receipt.
            # A locking read sees the other request's commit even under repeatable read.
            frappe.db.get_value("User", actor, "name", for_update=True)
            if frappe.db.get_value(CREATION_RECEIPT, key, "name", for_update=True):
                receipt = frappe.get_doc(CREATION_RECEIPT, key, for_update=True)
                receipt.check_permission("read")
                if receipt.owner != actor or receipt.intent_hash != digest or receipt.target_doctype != doctype:
                    frappe.throw("Request ID already used", SauresConflict)
                ensure_active(doctype, receipt.target_name, lock=True)
                if doctype == CP:
                    return row(get_cp(receipt.target_name))
                if doctype == "CRM Task":
                    task = frappe.get_doc(doctype, receipt.target_name)
                    task.check_permission("read")
                    from ..tasks import check_reference
                    check_reference(task)
                    if "doc" in payload:
                        return task.copy_with_fieldlevel_read_permissions().as_dict()
                    if task.reference_doctype != CP or task.reference_docname != payload["counterparty"]:
                        frappe.throw("Task relation changed", SauresConflict)
                    return {"name": receipt.target_name}
                cp = get_cp(payload["counterparty"], write=True)
                if doctype == "Comment":
                    comments = get_document_comments(CP, cp.name, ["name"], ["Comment"],
                                                     extra_filters=[["name", "=", receipt.target_name]])
                    if not comments:
                        frappe.throw("Comment unavailable", frappe.PermissionError)
                else:
                    native_match(doctype, receipt.target_name, cp)
                return {"name": receipt.target_name}

            result = fn(*args, **kwargs)
            if not result.get("conflict"):
                with internal_write("saures_creation"):
                    frappe.get_doc({
                        "doctype": CREATION_RECEIPT, "request_id": key, "intent_hash": digest,
                        "target_doctype": doctype, "target_name": str(result["name"]),
                    }).insert()
            return result

        return execute
    return decorate


def valid_status(dt, name, create=True):
    status = parse(clean, name, "status", mandatory=True)
    doc = frappe.get_doc(dt, status)
    doc.check_permission("read")
    if create and doc.type not in ("Open", "Ongoing", "On Hold"):
        frappe.throw("A new record must start in a non-terminal status", frappe.ValidationError)
    return status


def native_contact(cp, first_name, last_name="", phone="", email="", designation="", extra_values=None):
    from ..fields import accepted_values
    require_permission("Contact", "create")
    first_name = parse(clean, first_name, "first name", mandatory=True)
    last_name = parse(clean, last_name, "last name")
    phone = parse(clean, phone, "phone", maximum=32)
    email = parse(clean, email, "email")
    designation = parse(clean, designation, "designation")
    # Validate optional contact inputs with same format, never invent a phone/email.
    parse(counterparty_data, {"display_name":first_name, "kind":KINDS[0], "legal_name":"", "inn":"", "kpp":"", "ogrn":"", "city":"", "phone":phone, "email":email})
    data = {"doctype":"Contact", "first_name":first_name, "last_name":last_name, "designation":designation, LINK:cp.name}
    data.update(accepted_values("Contact", extra_values))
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
    return re.fullmatch(r"[1-9][0-9]{0,4}", s) is not None


@frappe.whitelist(methods=["GET", "POST"])
def list_counterparties(q: str | None = None, kind: str | None = None, page: int = 1,
                        category: str | None = None, sort: str = "name", direction: str = "asc",
                        responsible: str | None = None):
    from ..fields import list_fields

    site_gate(); require_permission(CP,"read")
    extra_fields = [f for f in list_fields(CP) if f["state"] == "active"]
    sortable = {f["fieldname"] for f in extra_fields if f["fieldtype"] not in ("Small Text", "MultiSelect")}
    p = _page(page); q = parse(clean, q or "", "search", maximum=100)
    if kind and kind not in KINDS:
        frappe.throw("Invalid counterparty type", frappe.ValidationError)
    if sort not in {"name", "modified", "display_name", *sortable} or direction not in ("asc", "desc"):
        frappe.throw("Invalid sort order", frappe.ValidationError)
    filters = {"kind":kind} if kind else {}
    if responsible:
        filters["responsible"] = parse(clean, responsible, "responsible", mandatory=True, maximum=140)
    if category:
        filters["category"] = parse(clean, category, "category", mandatory=True)
    literal = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    searchable = ["name", "display_name", "legal_name", "inn", "phone", "email", "city"]
    searchable.extend(f["fieldname"] for f in extra_fields if f["fieldtype"] in ("Data", "URL", "Small Text", "Select"))
    or_filters = [[field, "like", f"%{literal}%"] for field in searchable] if q else []
    order = f"{sort} {direction}" + (", name asc" if sort != "name" else "")
    records = frappe.get_list(CP, fields=list(ROW_FIELDS), filters=filters, or_filters=or_filters,
                              order_by=order, offset=(p-1)*50, limit=51)
    return {"rows":[row(doc) for doc in records[:50]], "next_page":p+1 if len(records)>50 else None,
            **options()}


def staff_users(name=None):
    if not permission("User", "select"):
        return []
    filters = {"enabled": 1, "user_type": "System User", "name": ["!=", "Guest"]}
    if name:
        filters["name"] = name
    users = frappe.get_list("User", fields=["name", "full_name"], filters=filters, order_by="full_name asc")
    return [user for user in users if STAFF.intersection(frappe.get_roles(user.name))]


def options():
    def choices(dt):
        return frappe.get_list(dt, pluck="name", order_by="name asc") if permission(dt, "read") else []
    return {"categories": choices(CATEGORY), "users": staff_users(), "sources": choices(SOURCE)}


def check_staff(user):
    if user and not staff_users(user):
        frappe.throw("Select an enabled CRM user", frappe.PermissionError)


def check_links(data, cp=None):
    for field, dt in (("category", CATEGORY), ("source", SOURCE)):
        if data.get(field) and (not cp or data[field] != cp.get(field)):
            frappe.get_doc(dt, data[field]).check_permission("read")
    if data.get("responsible") and (not cp or data["responsible"] != cp.responsible):
        check_staff(data["responsible"])
    if data.get("primary_contact"):
        if not cp:
            frappe.throw("Select a contact after creating the counterparty", frappe.ValidationError)
        native_match("Contact", data["primary_contact"], cp)


def duplicates(data, confirm, cp=None):
    if type(confirm) is not int or confirm not in (0, 1):
        frappe.throw("Invalid duplicate confirmation", frappe.ValidationError)
    if confirm:
        return None
    table = frappe.qb.DocType(CP)
    matches = []
    for field in ("inn", "ogrn", "email", "display_name", "legal_name"):
        value = data[field]
        if value:
            matches.append(table[field] == value)
    if data["phone"]:
        phone = table.phone
        for char in "+() .-":
            phone = Replace(phone, char, "")
        matches.append(phone == re.sub(r"\D", "", data["phone"]))
    query = frappe.qb.get_query(CP, fields=["name", "display_name"], ignore_permissions=False,
                                filters={"name": ["!=", cp.name]} if cp else None, order_by="name asc")
    candidates = query.where(Criterion.any(matches)).run(as_dict=True)
    if candidates:
        return {"conflict": True, "duplicates": candidates}


def related(dt, cp, fields):
    if not permission(dt,"read"):
        return []
    rows = frappe.get_list(dt, filters={LINK:cp.name}, fields=fields, order_by="modified desc, name asc", limit=50)
    if dt in ("CRM Lead", "CRM Deal") and rows:
        from ..pipelines import LABEL
        names = {row.status for row in rows}
        labels = {row.name: row.get(LABEL) for row in frappe.get_list(
            dt + " Status", filters={"name": ["in", list(names)]}, fields=["name", LABEL], limit_page_length=0)}
        for row in rows:
            row.stage_label = labels.get(row.status)
    return rows


def _can_open(dt, name, cp):
    if not name or not permission(dt,"read"):
        return False
    try:
        doc=frappe.get_doc(dt,name)
        return doc.get(LINK)==cp.name and bool(doc.has_permission("read"))
    except (frappe.DoesNotExistError, frappe.PermissionError):
        return False


def history(cp):
    events = []
    for version in get_versions(cp):
        changes = [{"field": field, "old": old, "new": new}
                   for field, old, new in json.loads(version.data).get("changed", [])
                   if field in FIELDS]
        if changes:
            events.append({"creation": str(version.creation), "owner": version.owner, "changes": changes})
    events.append({"creation": str(cp.creation), "owner": cp.owner, "changes": []})
    return events


def comments(cp):
    rows = get_document_comments(CP, cp.name, ["name", "content", "owner", "creation"], ["Comment"],
                                 order_by="creation desc, name asc", limit=50)
    for item in rows:
        item.content = unescape(strip_html(item.content or ""))
    return rows


def tasks(cp):
    if not permission("CRM Task", "read"):
        return []
    rows = frappe.get_list("CRM Task", filters={LINK: cp.name},
                           fields=["name", "title", "assigned_to", "due_date", "status"],
                           order_by="modified desc, name asc", limit=50)
    for item in rows:
        item.name = str(item.name)
    return rows


@post
def interactions(doctype, name, channel="", event_type="", employee="", from_date="", to_date="", search="", cursor=""):
    from .interactions import read
    from .timeline import Page
    from ..mail_accounts import _staff

    _staff(site_gate(True))
    page = parse(Page, channel, event_type, employee, from_date, to_date, search, cursor)
    return read(doctype, parse(clean, name, "name", mandatory=True), page)


@frappe.whitelist(methods=["GET", "POST"])
def get_counterparty(name: str):
    from ..fields import card_values
    from ..telephony import history as calls
    site_gate(); cp = get_cp(name)
    writable = bool(cp.has_permission("write") and set(frappe.get_roles()).intersection(STAFF))
    return {
        "counterparty": row(cp), **card_values(cp), **options(), "limit": 50,
        "contacts": related("Contact", cp, ["name", "first_name", "last_name", "designation", "email_id", "mobile_no", "phone"]),
        "leads": related("CRM Lead", cp, ["name", "lead_name", "status", "custom_saures_contact"]),
        "deals": related("CRM Deal", cp, ["name", "status", "net_total", "contact", "custom_saures_project", "currency"]),
        "tasks": tasks(cp), "comments": comments(cp), "history": history(cp),
        "calls": calls(CP, cp.name),
        "can_open_organization": _can_open("CRM Organization", cp.native_organization, cp),
        "can_open_contact": _can_open("Contact", cp.native_contact, cp),
        "can_write": writable, "can_comment": writable,
        "can_create_lead": writable and permission("CRM Lead", "create"),
        "can_create_deal": writable and permission("CRM Deal", "create"),
        "can_create_contact": writable and cp.kind != KINDS[0] and permission("Contact", "create"),
        "can_create_task": writable and permission("CRM Task", "create"),
    }


@frappe.whitelist(methods=["POST"])
@create_once(CP)
def create_counterparty(data: dict | str, request_id: str | None = None, confirm_duplicates: int = 0,
                        extra_values: dict | str | None = None, contact_values: dict | str | None = None):
    from ..fields import accepted_values
    require_permission(CP,"create"); data = parse(counterparty_data,data)
    check_links(data)
    conflict = duplicates(data, confirm_duplicates)
    if conflict:
        return conflict
    with internal_write("saures_cp_write"):
        cp = frappe.get_doc({"doctype": CP, **data, **accepted_values(CP, extra_values)}).insert()
        if cp.kind == KINDS[0]:
            cp.native_contact = native_contact(cp, cp.display_name, phone=cp.phone or "", email=cp.email or "",
                                               extra_values=contact_values).name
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
def update_counterparty(name: str, expected_modified: str, data: dict | str, confirm_duplicates: int = 0,
                        extra_values: dict | str | None = None):
    from ..fields import accepted_values
    site_gate(True); clean_data = parse(counterparty_data,data); cp = get_cp(name,write=True,lock=True)
    if expected_modified != str(cp.modified):
        frappe.throw("Counterparty changed; refresh", SauresConflict)
    if clean_data["kind"] != cp.kind:
        frappe.throw("Counterparty type is immutable; separate reviewed change required", SauresConflict)
    check_links(clean_data, cp)
    conflict = duplicates(clean_data, confirm_duplicates, cp)
    if conflict:
        return conflict
    # Canonical CP data edited; independent native contact/org names are not
    # silently renamed, merged or modified by this operation.
    with internal_write("saures_cp_write"):
        cp.update(clean_data)
        cp.update(accepted_values(CP, extra_values))
        cp.save()
    return row(cp)


@frappe.whitelist(methods=["POST"])
@create_once("Contact")
def create_contact(counterparty: str, first_name: str, last_name: str, phone: str, email: str,
                   designation: str = "", request_id: str | None = None, extra_values: dict | str | None = None):
    cp = get_cp(counterparty,write=True,lock=True)
    if cp.kind == KINDS[0]:
        frappe.throw("A person already has a native contact", frappe.ValidationError)
    doc = native_contact(cp, first_name, last_name, phone, email, designation, extra_values)
    return {"name":doc.name}


@frappe.whitelist(methods=["POST"])
@create_once("CRM Lead")
def create_lead(counterparty: str, first_name: str, status: str, contact: str | None = None,
                request_id: str | None = None, extra_values: dict | str | None = None,
                pipeline: str | None = None):
    from ..fields import accepted_values

    actor = frappe.session.user; require_permission("CRM Lead","create")
    cp = get_cp(counterparty,write=True,lock=True)
    name = parse(clean,first_name,"lead name",mandatory=True)
    fields={"doctype":"CRM Lead","first_name":name,"status":valid_status("CRM Lead Status",status),"lead_owner":actor,LINK:cp.name}
    fields["source"] = cp.source
    chosen = contact or cp.primary_contact or cp.native_contact
    if chosen:
        fields["custom_saures_contact"] = native_match("Contact", chosen, cp).name
    if cp.native_organization:
        fields["organization"] = native_match("CRM Organization",cp.native_organization,cp).organization_name
    if pipeline is not None:
        fields["custom_saures_pipeline"] = pipeline
    fields.update(accepted_values("CRM Lead", extra_values))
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
@create_once("CRM Deal")
def create_deal(counterparty: str, status: str, contact: str | None = None, request_id: str | None = None,
                project: str = "", extra_values: dict | str | None = None,
                pipeline: str | None = None):
    from ..fields import accepted_values
    actor = frappe.session.user; require_permission("CRM Deal","create")
    cp=get_cp(counterparty,write=True,lock=True)
    fields = deal_fields(cp, status, actor, contact or cp.primary_contact)
    fields["source"] = cp.source
    fields["custom_saures_project"] = parse(clean, project, "project")
    fields["currency"] = frappe.db.get_single_value("FCRM Settings", "currency")
    if pipeline is not None:
        fields["custom_saures_pipeline"] = pipeline
    fields.update(accepted_values("CRM Deal", extra_values))
    doc = frappe.get_doc(fields).insert()
    return {"name":doc.name}


@frappe.whitelist(methods=["POST"])
def create_native_deal(doc: dict):
    """Resolve the CRM quick entry from the canonical party, never from names."""
    from ..fields import PREFIX, accepted_values
    actor = site_gate(True)
    require_permission("CRM Deal", "create")
    cp = get_cp(doc.get(LINK), write=True, lock=True)
    if doc.get("deal_owner") not in (None, "", actor):
        frappe.throw("Record owner cannot be injected", frappe.PermissionError)
    if doc.get("lead") or doc.get("contacts") or doc.get("products") or doc.get("converted"):
        frappe.throw("Unsupported quick entry fields", frappe.ValidationError)
    if doc.get("organization") and doc["organization"] != cp.native_organization:
        frappe.throw("Selected organization differs from counterparty", SauresConflict)
    if any(doc.get(k) for k in ("organization_name", "first_name", "last_name", "mobile_no", "email")):
        frappe.throw("Select the existing counterparty and contact", frappe.ValidationError)
    fields = deal_fields(cp, doc.get("status"), actor, doc.get("contact") or cp.primary_contact)
    fields["currency"] = frappe.db.get_single_value("FCRM Settings", "currency")
    fields["source"] = cp.source
    for key in ("custom_saures_project", "custom_saures_description", "expected_closure_date",
                "expected_deal_value", "next_step", "territory", "industry", "source"):
        if doc.get(key):
            fields[key] = doc[key]
    if doc.get("custom_saures_pipeline") is not None:
        fields["custom_saures_pipeline"] = doc["custom_saures_pipeline"]
    fields.update(accepted_values("CRM Deal", {key: value for key, value in doc.items() if key.startswith(PREFIX)}))
    return frappe.get_doc(fields).insert().name


@frappe.whitelist(methods=["POST"])
@create_once("CRM Task")
def create_task(counterparty: str, title: str, description: str = "", assigned_to: str = "",
                due_date: str = "", request_id: str | None = None):
    require_permission("CRM Task", "create")
    cp = get_cp(counterparty, write=True, lock=True)
    title = parse(clean, title, "title", mandatory=True)
    description = parse(multiline, description, "description")
    assigned_to = parse(clean, assigned_to, "assigned_to")
    check_staff(assigned_to)
    fields = {"doctype": "CRM Task", "title": title, "description": description,
              "assigned_to": assigned_to, "priority": "Medium", "status": "Todo",
              "reference_doctype": CP, "reference_docname": cp.name,
              "custom_saures_request_id": request_id}
    due_date = parse(clean, due_date, "due date", maximum=19)
    if due_date:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[ T][0-9]{2}:[0-9]{2}(?::[0-9]{2})?)?", due_date):
            frappe.throw("Invalid due date", frappe.ValidationError)
        fields["due_date"] = parse(datetime.fromisoformat, due_date)
        fields["all_day"] = int(len(due_date) == 10)
    doc = frappe.get_doc(fields).insert()
    return {"name": str(doc.name)}


@frappe.whitelist(methods=["POST"])
@create_once("Comment")
def add_comment(counterparty: str, content: str, request_id: str | None = None):
    cp = get_cp(counterparty, write=True, lock=True)
    cp.check_permission("read")
    content = parse(multiline, content, "content", mandatory=True)
    doc = cp.add_comment("Comment", text=frappe.utils.escape_html(content))
    return {"name": doc.name}
