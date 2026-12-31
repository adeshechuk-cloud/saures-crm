"""Preview and reassign open CRM tasks on an isolated B01 site."""
import json

import frappe

from .counterparty.api import STAFF, check_staff, parse, require_permission, site_gate
from .counterparty.install import synthetic_site
from .counterparty.validation import clean
from .tasks import CLOSED_STATUSES, TASK

LIMIT = 50
BUILTINS = ("Administrator", "Guest")


def transfer_enabled():
    return synthetic_site(frappe.local.site, frappe.conf) and frappe.conf.get("saures_b01") == 1


def _authorize():
    actor = site_gate(True)
    if not transfer_enabled() or "System Manager" not in frappe.get_roles(actor):
        frappe.throw("Передача доступна администраторам тестовой CRM.", frappe.PermissionError)
    require_permission("User", "read")
    require_permission(TASK, "read")
    require_permission(TASK, "write")


@frappe.whitelist(methods=["GET", "POST"])
def employees():
    """Disabled accounts remain selectable as sources only."""
    _authorize()
    users = frappe.get_list(
        "User", fields=["name", "full_name", "enabled"],
        filters={"user_type": "System User", "name": ["not in", list(BUILTINS)]},
        order_by="full_name asc, name asc", limit_page_length=0,
    )
    return {"items": [
        {"name": user.name, "full_name": user.full_name, "enabled": int(user.enabled)}
        for user in users if not user.enabled or STAFF.intersection(frappe.get_roles(user.name))
    ]}


def _pair(source, target, *, lock):
    source = parse(clean, source, "source", mandatory=True)
    target = parse(clean, target, "target", mandatory=True)
    if source.casefold() == target.casefold() or source in BUILTINS or target in BUILTINS:
        frappe.throw("Выберите двух разных сотрудников.", frappe.ValidationError)

    # Lock the accounts in a consistent order, including on reverse transfers.
    for name in sorted((source, target)):
        doc = frappe.get_doc("User", name, for_update=lock)
        doc.check_permission("read")
        if doc.name != name or doc.user_type != "System User":
            frappe.throw("Выберите сотрудника CRM.", frappe.ValidationError)
        if name == target and not doc.enabled:
            frappe.throw("Новый ответственный отключён.", frappe.ValidationError)
        if doc.enabled:
            check_staff(name)
    return source, target


@frappe.whitelist(methods=["GET", "POST"])
def preview(source: str, target: str):
    _authorize()
    source, _ = _pair(source, target, lock=False)
    filters = {"assigned_to": source, "status": ["not in", list(CLOSED_STATUSES)]}
    rows = frappe.get_list(
        TASK, filters=filters, fields=["name", "title", "modified"],
        order_by="name asc", limit_page_length=LIMIT,
    )
    total = len(rows)
    if total == LIMIT:
        counts = frappe.get_list(
            TASK, filters=filters, fields=[{"COUNT": "name", "as": "total"}], order_by="",
        )
        total = int(counts[0].total)
    return {"total": total, "items": [
        {"name": str(row.name), "title": row.title, "modified": str(row.modified)} for row in rows
    ]}


def _versions(items):
    if isinstance(items, str):
        if len(items) > 65536:
            frappe.throw("Превышен размер списка задач.", frappe.ValidationError)
        items = parse(json.loads, items)
    if not isinstance(items, list) or not 1 <= len(items) <= LIMIT:
        frappe.throw("Нужно выбрать от 1 до 50 задач.", frappe.ValidationError)
    versions = {}
    for item in items:
        if not isinstance(item, dict) or set(item) - {"name", "modified", "title"}:
            frappe.throw("Неверная строка предпросмотра.", frappe.ValidationError)
        name = parse(clean, item.get("name"), "name", mandatory=True)
        if name in versions:
            frappe.throw("Задача указана дважды.", frappe.ValidationError)
        versions[name] = parse(clean, item.get("modified"), "modified", maximum=40, mandatory=True)
    return versions


@frappe.whitelist(methods=["POST"])
def transfer(source: str, target: str, items):
    """Use native saves. A failed save rolls back the request; stale rows are skipped."""
    _authorize()
    versions = _versions(items)
    source, target = _pair(source, target, lock=True)
    moved = already = conflicts = 0
    conflict_names = []
    for name in sorted(versions):
        try:
            task = frappe.get_doc(TASK, name, for_update=True)
            task.check_permission("read")
            task.check_permission("write")
        except frappe.DoesNotExistError:
            conflicts += 1
            continue
        if str(task.name) != name or task.status in CLOSED_STATUSES:
            conflicts += 1
            conflict_names.append(name)
        elif task.assigned_to == target:
            already += 1
        elif task.assigned_to != source or str(task.modified) != versions[name]:
            conflicts += 1
            conflict_names.append(name)
        else:
            task.assigned_to = target
            task.save()
            moved += 1
    return {"moved": moved, "already": already, "conflicts": conflicts, "conflict_names": conflict_names}
