"""Chronological read-only history of an accessible CRM card."""
from heapq import merge
from html import unescape
from itertools import islice

import frappe
from frappe.core.doctype.comment.comment import get_document_comments
from frappe.utils import get_datetime, strip_html

from . import mail, mail_accounts, messenger, tasks, telephony
from .counterparty import api
from .integration_log import post

PAGE = 50


def _event(kind, row, stamp, channel, title, text="", **details):
    return dict(kind=kind, name=str(row.name), stamp=str(stamp), channel=channel,
                title=title or channel, text=text or "", **details)


def _pages(fetch, order="creation"):
    start = 0
    while True:
        rows = fetch(order_by=f"{order} desc, name desc", start=start, limit=PAGE)
        yield from rows
        if len(rows) < PAGE:
            return
        start += PAGE


def _letters(doctype, name):
    boxes = [box["name"] for box in mail_accounts.list_accounts()]
    if not boxes:
        return
    filters = {"email_account": ["in", boxes], "saures_key": ["is", "set"]}
    if doctype == api.CP:
        filters["saures_cp"] = name
    else:
        filters.update(saures_ref_type=doctype, saures_ref_name=name)

    def fetch(**kw):
        return frappe.get_all(mail.COMM, filters=filters, pluck="name", **kw)

    for key in _pages(fetch, "communication_date"):
        try:
            doc = mail.get_mail(key)
        except (frappe.PermissionError, frappe.DoesNotExistError):
            frappe.clear_last_message()
            continue
        yield _event("mail", doc, doc.communication_date, "Почта", doc.subject, doc.text_content,
                     sender=doc.sender, recipients=doc.recipients, thread=doc.saures_thread,
                     status=doc.saures_phase, files=mail.files(doc))


def _calls(doctype, name):
    if not api.permission(telephony.CALL, "read"):
        return
    filters = {"saures_uid": ["is", "set"]}
    if doctype == api.CP:
        filters["saures_counterparty"] = name
    else:
        links = frappe.get_all("Dynamic Link", filters=dict(parenttype=telephony.CALL,
                               link_doctype=doctype, link_name=name), pluck="parent")
        if not links:
            return
        filters["name"] = ["in", links]

    def fetch(**kw):
        return frappe.get_list(telephony.CALL, filters=filters, pluck="name", **kw)

    for key in _pages(fetch, "start_time"):
        try:
            doc = telephony.call_doc(key).copy_with_fieldlevel_read_permissions()
        except (frappe.PermissionError, frappe.DoesNotExistError):
            frappe.clear_last_message()
            continue
        direction = "Входящий" if doc.type == "Incoming" else "Исходящий"
        yield _event("call", doc, doc.start_time, "WestCall", f"{direction} · {doc.saures_client}",
                     doc.saures_transcript, audio=bool(doc.saures_audio), duration=doc.saures_duration,
                     status=doc.saures_result or doc.status, speech_status=doc.saures_speech_status)


def _messages(doctype, name, cp):
    # The same checks as opening a thread, including employee-only personal
    # Telegram accounts. Do not mark messages as read or poll the provider.
    dialogs = {}
    for key in frappe.get_all(messenger.DIALOG, filters={"cp": cp}, pluck="name"):
        try:
            account, dialog = messenger._dialog(key)
        except (frappe.PermissionError, frappe.DoesNotExistError):
            frappe.clear_last_message()
            continue
        dialogs[key] = dialog, messenger.BUSINESS if account.business_id else account.channel
    if not dialogs:
        return
    filters = {"dialog": ["in", list(dialogs)]}
    if doctype != api.CP:
        filters["lead" if doctype == "CRM Lead" else "deal"] = name

    def fetch(**kw):
        return frappe.get_all(messenger.MESSAGE, filters=filters,
                              fields=["dialog", "account", *messenger.FIELDS], **kw)

    for row in _pages(fetch, "stamp"):
        dialog, channel = dialogs[row.dialog]
        if row.account != dialog.account or not messenger._visible(row):
            continue
        yield _event("message", row, row.stamp, channel, dialog.title, unescape(row.body or ""),
                     dialog=row.dialog, filename=row.filename, attachment=row.attachment, mime=row.mime,
                     available=bool(row.available and row.status != messenger.DELETED),
                     size=row.size, sha=row.sha, status=row.status, direction=row.direction)


@post
def message(dialog, name):
    """Open a single visible message without changing unread counters."""
    if not isinstance(dialog, str) or not isinstance(name, str) or not dialog or not name:
        raise frappe.ValidationError("Укажите диалог и сообщение")
    account, _ = messenger._dialog(dialog)
    rows = frappe.get_all(messenger.MESSAGE, filters=dict(dialog=dialog, account=account.name, name=name),
                          fields=messenger.FIELDS, limit=1)
    if not rows or not messenger._visible(rows[0]):
        raise frappe.PermissionError
    row = rows[0]
    row.body = unescape(row.body or "")
    return row


def _documents(doctype, names, source):
    if not api.permission(source, "read"):
        return
    filters = dict(reference_doctype=doctype, reference_docname=["in", names])
    if source == "File":
        filters = dict(attached_to_doctype=doctype, attached_to_name=["in", names], is_folder=0)

    def fetch(**kw):
        return frappe.get_list(source, filters=filters, pluck="name", **kw)

    for key in _pages(fetch):
        doc = frappe.get_doc(source, key)
        if not doc.has_permission("read"):
            continue
        doc = doc.copy_with_fieldlevel_read_permissions()
        if source == "File":
            url = doc.file_url or ""
            if not url.startswith(("/files/", "/private/files/")) or not doc.is_downloadable():
                continue
            yield _event("file", doc, doc.creation, "Файл", doc.file_name, url=url, size=doc.file_size)
        elif source == tasks.TASK:
            yield _event("task", doc, doc.creation, "Задача", doc.title,
                         unescape(strip_html(doc.description or "")), status=doc.status)
        else:
            yield _event("note", doc, doc.creation, "Заметка", doc.title,
                         unescape(strip_html(doc.content or "")), doctype=source)


def _comments(doctype, name):
    def fetch(**kw):
        return get_document_comments(doctype, name, ["name", "creation", "content", "owner"],
                                     ["Comment"], **kw)

    for row in _pages(fetch):
        yield _event("note", row, row.creation, "Комментарий", row.owner,
                     unescape(strip_html(row.content or "")), doctype="Comment")


@post
def history(doctype, name, offset=0):
    messenger._user()
    if doctype not in (api.CP, *tasks.SALES) or not isinstance(name, str) or not name:
        raise frappe.ValidationError("Укажите карточку CRM")
    if not str(offset).isascii() or not str(offset).isdigit() or len(str(offset)) > 6 or int(offset) > 100000:
        raise frappe.ValidationError("Неверная страница")
    offset = int(offset)
    card = mail.target(doctype, name)
    cp = name if doctype == api.CP else card.get(api.LINK)
    references = {doctype: [name]}
    if doctype == api.CP:
        for sales_type in tasks.SALES:
            if api.permission(sales_type, "read"):
                linked = frappe.get_list(sales_type, filters={api.LINK: name}, pluck="name", limit_page_length=0)
                if linked:
                    references[sales_type] = linked

    streams = [_letters(doctype, name), _calls(doctype, name), _messages(doctype, name, cp),
               _comments(doctype, name)]
    for reference, names in references.items():
        for source in (tasks.TASK, "FCRM Note", "File"):
            streams.append(_documents(reference, names, source))
    # Each sorted stream breaks ties by name. The merge keeps stream order
    # across equal timestamps so consecutive pages have deterministic boundaries.
    ordered = merge(*streams, key=lambda row: get_datetime(row["stamp"]), reverse=True)
    page = list(islice(ordered, offset, offset + PAGE + 1))
    return {"items": page[:PAGE], "more": len(page) > PAGE}
