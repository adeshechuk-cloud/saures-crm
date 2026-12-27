"""Task lifecycle and internal notifications on the pinned Frappe CRM model."""
from datetime import timedelta

import frappe
from crm.fcrm.doctype.crm_notification.crm_notification import highlight, notification_html, notify_user
from crm.fcrm.doctype.crm_task.rules import CLOSED_STATUSES, TaskDue
from frappe.utils import cint, get_datetime, getdate, now_datetime

from .counterparty.api import CP, SauresConflict, check_staff, create_once, get_cp, parse, site_gate
from .counterparty.install import LINK
from .counterparty.archive import archived
from .counterparty.validation import request_key

TASK = "CRM Task"
KEY = "custom_saures_request_id"
COMPLETED = "custom_saures_completed_at"
MINUTES = "custom_saures_reminder_minutes"
OVERDUE = "custom_saures_overdue_for"
SALES = ("CRM Lead", "CRM Deal")


def ensure_schema():
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

    site_gate(True)
    fields = [
        dict(fieldname=LINK, fieldtype="Link", options=CP, label="Контрагент SAURES",
             insert_after="reference_docname", in_standard_filter=1, read_only=1),
        dict(fieldname=COMPLETED, fieldtype="Datetime", label="Дата завершения",
             insert_after="status", read_only=1),
        dict(fieldname=MINUTES, fieldtype="Int", label="Напомнить за (минуты, 0 — только просрочка)",
             insert_after="due_date", default="15"),
        dict(fieldname=KEY, fieldtype="Data", label="Ключ создания", insert_after="reminded_for",
             hidden=1, read_only=1, unique=1),
        dict(fieldname=OVERDUE, fieldtype="Datetime", label="Уведомление о просрочке",
             insert_after=KEY, hidden=1, read_only=1),
    ]
    meta = frappe.get_meta(TASK)
    for spec in fields:
        spec["no_copy"] = 1
        old = meta.get_field(spec["fieldname"])
        if old and (old.fieldtype != spec["fieldtype"] or (old.options or None) != spec.get("options")):
            raise RuntimeError("Conflicting CRM Task field: " + spec["fieldname"])
    create_custom_fields({TASK: fields}, update=True)
    if not frappe.db.get_column_index("tabCRM Task", KEY, unique=True):
        raise RuntimeError("Missing task request key constraint")
    # Existing reference pairs are authoritative. Never infer a link from a title.
    for dt in (CP, *SALES):
        names = frappe.get_all(TASK, filters={"reference_doctype": dt, LINK: ["is", "not set"]},
                               fields=["name", "reference_docname"])
        for task in names:
            if task.reference_docname:
                cp = frappe.db.get_value(dt, task.reference_docname, "name" if dt == CP else LINK)
                if cp:
                    frappe.db.set_value(TASK, task.name, LINK, cp, update_modified=False)


@frappe.whitelist(methods=["POST", "PUT"])
def insert(doc: str | dict | None = None):
    """Preserve the framework insertion path for every other DocType."""
    from frappe.client import insert as native_insert

    data = frappe.parse_json(doc)
    if not isinstance(data, dict) or data.get("doctype") != TASK:
        return native_insert(doc)
    return _insert_task(data, data.get(KEY))


@create_once(TASK)
def _insert_task(doc, request_id):
    from frappe.client import insert as native_insert

    return native_insert(doc)


def check_reference(doc):
    dt, name = doc.reference_doctype, doc.reference_docname
    if not dt and not name:
        return None
    if not name or dt not in (CP, *SALES, "Contact", "CRM Organization"):
        frappe.throw("Invalid task reference", frappe.ValidationError)
    if dt == CP:
        return get_cp(name, write=True).name
    record = frappe.get_doc(dt, name)
    record.check_permission("write")
    if dt in SALES or record.get(LINK):
        return get_cp(record.get(LINK)).name
    return None


def validate_task(doc):
    site_gate(True)
    before = doc.get_doc_before_save()
    if before:
        for key in ("reference_doctype", "reference_docname", KEY):
            if (before.get(key) or "") != (doc.get(key) or ""):
                frappe.throw("Task reference and request key are immutable", SauresConflict)
        doc.set(KEY, before.get(KEY) or None)
    else:
        # Direct REST/import writes also need an idempotency key. The unique
        # index rejects a second insert even if it bypasses frappe.client.insert.
        doc.set(KEY, parse(request_key, doc.get(KEY)))
    doc.set(LINK, check_reference(doc))
    if not before or before.assigned_to != doc.assigned_to:
        check_staff(doc.assigned_to)
        if before and not doc.assigned_to and before.assigned_to:
            doc.unassign_from_previous_user(before.assigned_to)
    if doc.start_date and doc.due_date and getdate(doc.start_date) > getdate(doc.due_date):
        frappe.throw("Start date is later than due date", frappe.ValidationError)
    minutes = doc.get(MINUTES)
    if minutes is None or minutes == "":
        minutes = 15
    minutes = str(minutes)
    if not minutes.isascii() or not minutes.isdigit() or len(minutes) > 5 or int(minutes) > 10080:
        frappe.throw("Reminder interval must be 0–10080 minutes", frappe.ValidationError)
    doc.set(MINUTES, int(minutes))
    completed = None
    if doc.status == "Done":
        completed = before.get(COMPLETED) if before and before.status == "Done" else now_datetime()
    doc.set(COMPLETED, completed)
    # Keep server markers on partial updates and clear them only on rescheduling.
    doc.all_day = cint(doc.all_day)
    if doc.all_day and doc.due_date:
        doc.set_all_day_due_date()
    same = (before and before.assigned_to == doc.assigned_to and cint(before.all_day) == doc.all_day
            and before.due_date and doc.due_date
            and get_datetime(before.due_date) == get_datetime(doc.due_date))
    for key in ("reminded_for", OVERDUE):
        doc.set(key, before.get(key) if same else None)


def period_condition(period):
    due = TaskDue()
    task = frappe.qb.DocType(TASK)
    if period == "late":
        return due.overdue_condition(task)
    if period not in ("today", "week", "upcoming"):
        frappe.throw("Invalid task period", frappe.ValidationError)
    start = due.today
    if period == "week":
        start -= timedelta(days=start.weekday())
    if period == "upcoming":
        start += timedelta(days=1)
    end = None if period == "upcoming" else start + timedelta(days=7 if period == "week" else 1)
    return task.status.notin(CLOSED_STATUSES) & date_range(task, due, start, end)


def date_range(task, due, start, end):
    # Timed tasks use system time, all-day tasks retain their civil date.
    days = (task.all_day == 1) & (task.due_date >= start)
    timed = (task.all_day == 0) & (task.due_date >= due._day_start(start))
    if end:
        days &= task.due_date < end
        timed &= task.due_date < due._day_start(end)
    return days | timed


@frappe.whitelist()
def calendar_events(doctype, start, end, filters=None, **kwargs):
    site_gate()
    if doctype != TASK:
        frappe.throw("Invalid calendar", frappe.ValidationError)
    due = TaskDue()
    first = due.user_time(get_datetime(start)).date()
    last = due.user_time(get_datetime(end)).date()
    if not 0 < (last - first).days <= 370:
        frappe.throw("Invalid calendar range", frappe.ValidationError)
    query = frappe.qb.get_query(
        TASK, fields=["name", "title", "due_date", "all_day", "status"],
        filters=frappe.parse_json(filters or []), ignore_permissions=False,
    )
    rows = query.where(date_range(frappe.qb.DocType(TASK), due, first, last)).run(as_dict=True)
    for row in rows:
        row.convert_to_user_tz = int(not row.all_day)
    return rows


def pending_marker(task, due):
    if not task.due_date or task.status in CLOSED_STATUSES or not task.assigned_to:
        return None
    deadline = get_datetime(task.due_date)
    if due.is_overdue(task):
        return OVERDUE if task.get(OVERDUE) != deadline else None
    if task.all_day:
        deadline = due._day_start(deadline.date() + timedelta(days=1))
    if (task.get(MINUTES) and task.reminded_for != task.due_date
            and due.now >= deadline - timedelta(minutes=task.get(MINUTES))):
        return "reminded_for"
    return None


def send_reminders():
    """Only CRM Notification; no email, external transport or implicit commits."""
    site_gate(True)
    now = now_datetime()
    task = frappe.qb.DocType(TASK)
    candidates = (frappe.qb.from_(task).select(task.name, task.assigned_to)
                  .where(task.status.notin(CLOSED_STATUSES) & task.assigned_to.isnotnull()
                         & (task.due_date <= now + timedelta(days=8))
                         & (task[OVERDUE].isnull() | (task[OVERDUE] != task.due_date)))
                  .orderby(task.name).run(as_dict=True))
    for row in candidates:
        if not row.assigned_to:
            continue
        due = TaskDue(row.assigned_to, now)
        current = frappe.get_doc(TASK, row.name, for_update=True)
        if current.assigned_to != row.assigned_to or archived(TASK, current.name, lock=True):
            continue
        marker = pending_marker(current, due)
        if not marker or not frappe.has_permission(
                TASK, "read", doc=current, user=row.assigned_to):
            continue
        user = frappe.db.get_value("User", row.assigned_to, ["enabled", "user_type"], as_dict=True)
        if not user or not user.enabled or user.user_type != "System User":
            continue
        label = "Просрочена" if marker == OVERDUE else "Предстоит"
        deadline = (getdate(current.due_date) if current.all_day
                    else due.user_time(current.due_date).strftime("%d.%m.%Y %H:%M"))
        message = f"{label} · {current.title} · {deadline}"
        reference = (current.reference_doctype, current.reference_docname)
        if reference[0] not in SALES or not frappe.has_permission(
                reference[0], "read", doc=reference[1], user=row.assigned_to):
            reference = (TASK, current.name)
        notify_user(dict(assigned_to=row.assigned_to, notification_type="Reminder",
                         message=frappe.utils.escape_html(message),
                         notification_text=notification_html(highlight(message)),
                         reference_doctype=TASK, reference_docname=current.name,
                         redirect_to_doctype=reference[0], redirect_to_docname=reference[1]))
        frappe.db.set_value(TASK, current.name, marker, current.due_date, update_modified=False)


def protect_request(doc, method=None):
    if doc.get(KEY):
        frappe.throw("Tasks with a request key retain their creation history", frappe.PermissionError)
