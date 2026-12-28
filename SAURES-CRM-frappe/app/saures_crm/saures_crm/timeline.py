"""Single message deep links and the original offset API over the shared timeline."""
from html import unescape

import frappe

from . import messenger, telephony
from .counterparty import api
from .integration_log import post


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


def _legacy(event):
    kind = event["event_type"]
    labels = {"mail": "Почта", "call": "WestCall", "note": "Заметка", "comment": "Комментарий",
              "file": "Файл", "task": "Задача"}
    channel = {"Telegram Bot": "Telegram", "Telegram Personal": messenger.personal.CHANNEL}.get(
        event["channel"], event["channel"])
    row = dict(event, kind=kind, channel=labels.get(kind, channel), text=event["summary"], title=event["summary"])
    row["doctype"] = row.pop("source")
    if kind == "call" and row.get("transcript"):
        row["text"] = telephony.call_doc(row["name"]).copy_with_fieldlevel_read_permissions().saures_transcript
    if kind in ("message", "file") and event["files"]:
        row.update(event["files"][0])
    return row


@post
def history(doctype, name, offset=0):
    if not str(offset).isascii() or not str(offset).isdigit() or len(str(offset)) > 6 or int(offset) > 100000:
        raise frappe.ValidationError("Неверная страница")
    from .counterparty.interactions import read
    from .counterparty.timeline import Page
    from .counterparty.validation import clean
    messenger._user()
    page = Page()
    page.size = int(offset) + 50
    result = read(doctype, api.parse(clean, name, "name", mandatory=True), page)
    return {"items": [_legacy(row) for row in result["events"][int(offset):]], "more": bool(result["next_cursor"])}
