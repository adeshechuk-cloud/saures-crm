"""Read-only timeline over native records and the existing private channel ACLs."""
import json
from html import unescape
from urllib.parse import quote

import frappe
from crm.api.activities import get_readable_fields
from crm.fcrm.doctype.crm_task.rules import CLOSED_STATUSES, TaskDue
from frappe.utils import get_datetime, strip_html

from .. import mail, mail_accounts, messenger, telephony
from ..tasks import SALES, TASK
from . import api
from .api import CP, LINK, RECEIPT
from .archive import archived, ensure_active

LEAD, DEAL = SALES
RELATIONS = {LEAD: "lead", DEAL: "deal", "Contact": "contact", TASK: "task"}
CHANGES = {"status": "Статус", "responsible": "Ответственный", "lead_owner": "Ответственный",
           "deal_owner": "Ответственный", "assigned_to": "Исполнитель"}


def _stamp(value):
    return get_datetime(value).isoformat(" ", timespec="microseconds")


def _visible(fn, *args, **kwargs):
    """A hidden or deleted related document must not suppress the rest of the card."""
    try:
        return fn(*args, **kwargs)
    except (frappe.PermissionError, frappe.DoesNotExistError):
        frappe.clear_messages()
        return None


def _rows(dt, filters, fields, page=None, stamp="creation", private=False):
    # Private integration DocTypes deliberately deny native lists. Their explicit
    # account and reference checks below must run before any filter or summary.
    if not private and not api.permission(dt, "read"):
        return
    fetch = frappe.get_all if private else frappe.get_list
    start = 0
    while True:
        batch = fetch(dt, filters=filters, fields=["name", stamp, *fields], start=start, limit=50,
                      order_by=f"{stamp} desc, name desc")
        for row in batch:
            if not row.get(stamp):
                continue
            if page and page.full_before(_stamp(row.get(stamp))):
                return
            yield row
        if len(batch) < 50:
            return
        start += len(batch)


def _event(dt, row, kind, summary, links, *, channel="crm", stamp=None, employee=None, **values):
    return dict(id=f"{dt}:{row.name}", source=dt, name=str(row.name), channel=channel, event_type=kind,
                stamp=_stamp(stamp or row.creation), employee=employee or row.get("owner"),
                status=values.pop("status", None), direction=values.pop("direction", ""),
                summary=(summary or "").strip()[:400], files=values.pop("files", []), **links, **values)


def _cards(cp):
    refs = {(CP, cp.name): dict(counterparty=cp.name)}
    for dt, fields in (("Contact", []), ("CRM Organization", []),
                       (LEAD, ["custom_saures_contact"]), (DEAL, ["contact"])):
        for row in _rows(dt, {LINK: cp.name}, fields):
            if archived(dt, row.name) or not frappe.has_permission(dt, "read", row.name):
                continue
            links = dict(counterparty=cp.name)
            if dt in RELATIONS:
                links[RELATIONS[dt]] = row.name
            contact = row.get("custom_saures_contact") or row.get("contact")
            if contact and ("Contact", contact) in refs:
                links["contact"] = contact
            refs[dt, row.name] = links
    return refs


def _scope(cp, target, page):
    refs = _cards(cp)
    if target not in refs:
        raise frappe.PermissionError
    selected = set(refs) if target[0] == CP else {target}
    for row in _rows(RECEIPT, {"counterparty": cp.name}, ["lead", "deal", "owner"]):
        lead, deal = (LEAD, row.lead), (DEAL, row.deal)
        if (lead not in refs or deal not in refs or target[0] != CP and target not in (lead, deal)
                or not frappe.has_permission(RECEIPT, "read", row.name)
                or frappe.db.get_value(DEAL, row.deal, "lead") != row.lead):
            continue
        if target == lead:
            selected.add(deal)
        page.add(_event(RECEIPT, row, "conversion", "Лид преобразован в сделку",
                        {**refs[deal], "lead": row.lead}))
    return {key: refs[key] for key in selected}, refs


def _tasks(cp, refs, cards, page):
    clock = TaskDue()
    fields = ["reference_doctype", "reference_docname", "title", "due_date", "status",
              "assigned_to", "owner", "all_day"]
    for row in _rows(TASK, {LINK: cp.name}, fields):
        ref = row.reference_doctype, row.reference_docname
        if ref not in cards or archived(TASK, row.name) or not frappe.has_permission(TASK, "read", row.name):
            continue
        task = TASK, str(row.name)
        cards[task] = {**cards[ref], "task": task[1]}
        if ref not in refs:
            continue
        refs[task] = cards[task]
        event = _event(TASK, row, "task", row.title, refs[task], employee=row.assigned_to,
                       status=row.status, due_date=str(row.due_date) if row.due_date else None)
        page.add(event, upcoming=bool(row.due_date and row.status not in CLOSED_STATUSES
                                      and not clock.is_overdue(row)))


def _native(refs, page):
    fields = {}
    for (dt, name), links in refs.items():
        start = 0
        while True:
            rows = api.get_document_comments(dt, name, ["name", "content", "owner", "creation"], ["Comment"],
                                             order_by="creation desc, name desc", start=start, limit=50)
            for row in rows:
                page.add(_event("Comment", row, "comment", unescape(strip_html(row.content or "")), links))
            if len(rows) < 50 or page.full_before(_stamp(rows[-1].creation)):
                break
            start += len(rows)
        if dt in (CP, *SALES, TASK):
            if dt not in fields:
                fields[dt] = get_readable_fields(dt)
            for row in _rows("Version", {"ref_doctype": dt, "docname": name}, ["owner", "data"], page, private=True):
                changes = [f"{CHANGES[k]}: {old or '—'} → {new or '—'}"
                           for k, old, new in json.loads(row.data).get("changed", [])
                           if k in CHANGES and k in fields[dt]]
                if changes:
                    page.add(_event("Version", row, "change", ", ".join(changes), links))
        filters = {"reference_doctype": dt, "reference_docname": name}
        for row in _rows("FCRM Note", filters, ["owner", "title", "content"], page):
            if frappe.has_permission("FCRM Note", "read", row.name):
                text = unescape(strip_html(row.get("content") or ""))
                page.add(_event("FCRM Note", row, "note", f"{row.title or ''} {text}", links))
        filters = {"attached_to_doctype": dt, "attached_to_name": name, "is_private": 1}
        for row in _rows("File", filters, ["owner"], page):
            doc = frappe.get_doc("File", row.name).copy_with_fieldlevel_read_permissions()
            if not (doc.is_downloadable() and (doc.file_url or "").startswith("/private/files/")):
                continue
            doc.validate_file_path()
            file = dict(name=row.name, filename=doc.file_name, url=quote(doc.file_url))
            page.add(_event("File", row, "file", doc.file_name, links, files=[file]))


def _mail(cp, refs, page):
    filters = {"saures_cp": cp.name, "saures_key": ["is", "set"], "saures_phase": ["in", ["Received", "Sent"]]}
    fields = ["saures_ref_type", "saures_ref_name", "email_account"]
    accounts = {}
    for row in _rows(mail.COMM, filters, fields, stamp="communication_date", private=True):
        ref = row.saures_ref_type, row.saures_ref_name
        if ref not in refs or not row.email_account:
            continue
        if row.email_account not in accounts:
            accounts[row.email_account] = _visible(mail_accounts.account, row.email_account, active=False)
        account = accounts[row.email_account]
        if not account:
            continue
        doc = _visible(mail.get_mail, row.name)
        if not doc:
            continue
        event = _event(mail.COMM, doc, "mail", f"{doc.subject or ''} {doc.text_content or ''}", refs[ref],
                       channel="mail", stamp=doc.communication_date, employee=account.saures_responsible,
                       direction="in" if doc.saures_phase == "Received" else "out",
                       status=doc.saures_phase, files=mail.files(doc))
        page.add(event, external=True)


def _links(cp, relations, refs, cards):
    # A secondary link grants no access to a hidden primary document.
    links = dict(counterparty=cp.name)
    in_scope = (CP, cp.name) in refs
    contacts = set()
    for dt, name in relations:
        if not name:
            continue
        key = dt, str(name)
        if key not in cards:
            return None
        if dt in SALES:
            in_scope |= key in refs
            if cards[key].get("contact"):
                contacts.add(cards[key]["contact"])
        if dt in RELATIONS:
            links[RELATIONS[dt]] = key[1]
    if "contact" not in links and len(contacts) == 1:
        links["contact"] = contacts.pop()
    return links if in_scope else None


def _calls(cp, refs, cards, page):
    filters = {"saures_counterparty": cp.name, "saures_uid": ["is", "set"]}
    for row in _rows(telephony.CALL, filters, [], stamp="start_time"):
        doc = _visible(telephony.call_doc, row.name)
        if not doc:
            continue
        doc = doc.copy_with_fieldlevel_read_permissions()
        links = _links(cp, ((link.link_doctype, link.link_name) for link in doc.links), refs, cards)
        if not links:
            continue
        event = _event(telephony.CALL, doc, "call", doc.saures_client, links, channel="call",
                       stamp=doc.start_time, employee=doc.saures_employee, status=doc.saures_result,
                       direction="out" if doc.type == "Outgoing" else "in",
                       audio=bool(doc.saures_audio), transcript=bool(doc.saures_transcript))
        page.add(event, external=True)


def _messages(cp, refs, cards, page):
    dialogs = {}
    for name in frappe.get_all(messenger.DIALOG, filters={"cp": cp.name}, pluck="name"):
        pair = _visible(messenger._dialog, name)
        if pair and pair[1].cp == cp.name:
            dialogs[name] = pair[0]
    if not dialogs:
        return
    filters = {"dialog": ["in", list(dialogs)], "status": ["!=", messenger.DELETED]}
    fields = ["dialog", "account", *(key for key in messenger.FIELDS if key not in ("stamp", "name"))]
    for row in _rows(messenger.MESSAGE, filters, fields, stamp="stamp", private=True):
        account = dialogs[row.dialog]
        if account.name != row.account or not messenger._visible(row):
            continue
        links = _links(cp, ((LEAD, row.lead), (DEAL, row.deal), (TASK, row.task)), refs, cards)
        if not links:
            continue
        channel = messenger.BUSINESS if account.business_id else account.channel
        channel = {"Telegram": "Telegram Bot", messenger.personal.CHANNEL: "Telegram Personal"}.get(channel, channel)
        files = []
        if row.available and row.filename:
            files.append(dict(name=row.name, filename=row.filename, mime=row.mime, sha=row.sha, sha256=row.sha,
                              size=row.size, attachment=row.attachment, available=row.available))
        event = _event(messenger.MESSAGE, row, "message", unescape(row.body or ""), links, channel=channel,
                       stamp=row.stamp, employee=account.employee, direction=row.direction,
                       status=row.status, files=files, dialog=row.dialog)
        page.add(event, external=bool(row.direction == "in" or row.external_id
                                      or row.status == messenger.REVIEWED["found"]))


def read(doctype, name, page):
    if doctype not in (CP, *SALES):
        raise frappe.PermissionError
    if doctype == CP:
        cp = api.get_cp(name)
        name = cp.name
    else:
        doc = frappe.get_doc(doctype, name)
        doc.check_permission("read")
        ensure_active(doctype, doc.name)
        cp = api.get_cp(doc.get(LINK))
        name = doc.name
    refs, cards = _scope(cp, (doctype, name), page)
    _tasks(cp, refs, cards, page)
    _mail(cp, refs, page)
    _calls(cp, refs, cards, page)
    _messages(cp, refs, cards, page)
    _native(refs, page)
    return page.result()
