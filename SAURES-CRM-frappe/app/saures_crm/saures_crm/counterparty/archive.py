"""Append-only compensation for synthetic imports. Keep native records and their history."""
from hashlib import sha256
import json
from uuid import NAMESPACE_URL, uuid5

import frappe

from .install import LINK

RECEIPT = "Saures Creation Receipt"
CP = "Saures Counterparty"
RECORDS = (CP, "Contact", "CRM Organization", "CRM Deal", "CRM Task")
RELATED = {
    "ToDo": ("reference_type", "reference_name"),
    "Comment": ("reference_doctype", "reference_name"),
    "File": ("attached_to_doctype", "attached_to_name"),
    "Communication": ("reference_doctype", "reference_name"),
    "CRM Call Log": ("reference_doctype", "reference_docname"),
    "FCRM Note": ("reference_doctype", "reference_docname"),
    "Dynamic Link": ("link_doctype", "link_name"),
    "DocShare": ("share_doctype", "share_name"),
    "CRM Notification": ("notification_type_doctype", "notification_type_doc"),
    "Version": ("ref_doctype", "docname"),
}


def marker(doctype, name):
    return str(uuid5(NAMESPACE_URL, "saures:archive:" + json.dumps([doctype, str(name)])))


def archived(doctype, name, lock=False):
    if doctype not in RECORDS or not name:
        return False
    return bool(frappe.db.get_value(RECEIPT, {"name": marker(doctype, name), "target_doctype": doctype,
                                            "target_name": str(name), "custom_saures_batch": ["is", "set"]},
                                    "name", for_update=lock))


def ensure_active(doctype, name, lock=False):
    if archived(doctype, name, lock):
        frappe.throw("Импорт отменён. Запись сохранена в истории", frappe.PermissionError)


def active_query(user=None, doctype=None):
    # The hook receives the framework's DocType, never an unchecked SQL identifier.
    if doctype not in (*RECORDS, "ToDo"):
        raise ValueError("Unexpected archive query")
    table = f"`tab{doctype}`"
    target = f"{table}.reference_type" if doctype == "ToDo" else frappe.db.escape(doctype)
    name = f"{table}.reference_name" if doctype == "ToDo" else f"{table}.name"
    return (f"NOT EXISTS (SELECT 1 FROM `tab{RECEIPT}` AS cancelled "
            f"WHERE cancelled.target_doctype = {target} AND cancelled.target_name = {name} "
            """AND LOCATE('{"rollback":', cancelled.custom_saures_batch) = 1)""")


def protect(doc, method=None):
    if doc.doctype in RECORDS:
        if not doc.is_new():
            ensure_active(doc.doctype, doc.name, lock=True)
        if doc.get(LINK):
            frappe.db.get_value(CP, doc.get(LINK), "name", for_update=True)
            ensure_active(CP, doc.get(LINK), lock=True)
    for row in (doc, doc.get_doc_before_save()):
        if not row:
            continue
        if doc.doctype in RELATED:
            dt, name = RELATED[doc.doctype]
            check_link(row.get(dt), row.get(name))
        if doc.doctype == "CRM Notification":
            check_link(row.get("reference_doctype"), row.get("reference_name"))
        for link in row.get("links") or []:
            check_link(link.get("link_doctype"), link.get("link_name"))


def check_link(doctype, name):
    if doctype in RECORDS and name:
        frappe.db.get_value(doctype, name, "name", for_update=True)
        ensure_active(doctype, name, lock=True)


def digest(rows):
    return sha256(json.dumps(rows, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()


def snapshot(records):
    """Capture stored fields, child tables and related activity, including native assignments."""
    names = {dt: [] for dt in RECORDS}
    for dt, name, _ in records:
        names[dt].append(str(name))
    data = {}
    for dt, ids in names.items():
        if not ids:
            continue
        for name in sorted(ids):
            doc = frappe.get_doc(dt, name, for_update=True)
            doc.check_permission("read")
            data[dt, name] = digest(doc.as_dict())
        for related, (type_field, name_field) in RELATED.items():
            rows = frappe.db.get_values(related, {type_field: dt, name_field: ["in", ids]},
                                        "*", as_dict=True, order_by="name asc", for_update=True)
            if rows:
                data[related, dt] = digest(rows)
        redirects = frappe.db.get_values("CRM Notification", {"reference_doctype": dt, "reference_name": ["in", ids]},
                                         "*", as_dict=True, order_by="name asc", for_update=True)
        if redirects:
            data["notification_redirect", dt] = digest(redirects)
    cp = names[CP][0]
    for dt in ("CRM Lead", *RECORDS[1:]):
        linked = frappe.db.get_values(dt, {LINK: cp}, "name", order_by="name asc", for_update=True)
        data["links", dt] = digest([str(row[0]) for row in linked])
    return {"/".join(key): value for key, value in data.items()}
