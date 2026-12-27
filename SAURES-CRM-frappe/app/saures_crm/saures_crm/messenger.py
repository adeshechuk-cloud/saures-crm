"""Private bot conversations. The account lock serializes cursor and delivery changes."""
from datetime import datetime, timedelta
from hashlib import sha256
from html import escape, unescape
import json
import re
from uuid import uuid5, NAMESPACE_URL

import frappe
from frappe.utils import now_datetime
from frappe.utils.password import set_encrypted_password, remove_encrypted_password

from . import bots, tasks, messenger_files
from .counterparty import api
from .counterparty.archive import ensure_active
from .mail_accounts import _admin, _staff, _text, _flag
from .telephony import writing, _writing, site_time

ACCOUNT = "Saures Messenger Account"
DIALOG = "Saures Messenger Dialog"
MESSAGE = "Saures Messenger Message"
post = frappe.whitelist(methods=["POST"])
PUBLIC = ("name", "title", "channel", "employee", "verified", "enabled", "checked", "synced",
          "error", "external_id", "retry_at", "sync_failures")
FIELDS = ("name", "body", "direction", "status", "stamp", "external_id", "reply", "lead", "deal",
          "task", "edited", "attachment", "filename", "size", "mime", "sha", "available")
UNKNOWN = "Результат неизвестен"
PENDING = "Отправляется"
REVIEWED = {"found": "Сверено вручную: найдено в переписке",
            "absent": "Сверено вручную: не найдено в переписке"}
SYNC_QUEUE = "saures_messenger"


def guard(doc, method=None):
    if doc.doctype == "DocShare":
        if doc.share_doctype in (ACCOUNT, DIALOG, MESSAGE):
            raise frappe.PermissionError
        return
    if _writing.get() is not doc or method not in ("before_insert", "before_validate"):
        raise frappe.PermissionError


def deny(*args, **kwargs):
    return False


def hidden(*args, **kwargs):
    return "1=0"


def _store(doc):
    with writing(doc):
        doc.save(ignore_permissions=True)


def _user():
    user = api.site_gate(True)
    _staff(user)
    return user


def _account(name, lock=False):
    user = _user()
    doc = frappe.get_doc(ACCOUNT, name, for_update=lock)
    if user != "Administrator" and user != doc.employee:
        raise frappe.PermissionError
    _staff(doc.employee)
    return doc


def _dialog(name, lock=False):
    doc = frappe.get_doc(DIALOG, name)
    account = _account(doc.account, lock)
    if lock:
        doc = frappe.get_doc(DIALOG, name, for_update=True)
    if doc.cp:
        api.get_cp(doc.cp)
    return account, doc


def _message(name):
    doc = frappe.get_doc(MESSAGE, name)
    account, dialog = _dialog(doc.dialog, True)
    doc = frappe.get_doc(MESSAGE, name, for_update=True)
    if doc.account != account.name:
        raise frappe.PermissionError
    return account, dialog, doc


def _public(doc):
    data = {key: doc.get(key) for key in PUBLIC}
    data.update(configured=bool(doc.token), admin=frappe.session.user == "Administrator")
    return data


@post
def accounts():
    user = _user()
    filters = {} if user == "Administrator" else {"employee": user}
    return [_public(frappe.get_doc(ACCOUNT, name)) for name in
            frappe.get_all(ACCOUNT, filters=filters, pluck="name", order_by="title")]


@post
def save(title, channel, employee, token="", name=""):
    _admin()
    _staff(employee)
    if channel not in bots.HOSTS:
        raise frappe.ValidationError("Выберите канал")
    doc = _account(name, True) if name else frappe.new_doc(ACCOUNT)
    if name and (doc.channel != channel or doc.employee != employee):
        raise frappe.ValidationError("Канал и сотрудник закреплены за подключением")
    doc.update(dict(title=_text(title, 100), channel=channel, employee=employee))
    if token:
        bots.validate_token(channel, token)
        doc.update(dict(token="********", verified=0, enabled=0, checked=None, error=None))
    _store(doc)
    if token:
        set_encrypted_password(ACCOUNT, doc.name, token, "token")
    return doc.name


def _failure(doc, exc):
    doc.error = str(exc)
    if exc.revoked:
        doc.verified = doc.enabled = 0
    if exc.retry:
        try:
            doc.retry_at = now_datetime() + timedelta(seconds=max(1, exc.retry))
        except OverflowError:
            doc.retry_at = datetime.max
            doc.verified = doc.enabled = 0
    _store(doc)
    return _public(doc)


def _ready(doc, active=True):
    if not doc.token or (active and not (doc.verified and doc.enabled)):
        raise frappe.ValidationError("Подключение выключено")
    if doc.retry_at and doc.retry_at > now_datetime():
        raise frappe.ValidationError("Дождитесь окончания ограничения частоты")
    return doc.get_password("token")


@post
def check(name):
    _admin()
    doc = _account(name, True)
    token = _ready(doc, False)
    doc.checked = now_datetime()
    try:
        identity = bots.identity(doc.channel, token)
        if doc.external_id and identity != doc.external_id:
            raise bots.Failure("Токен другого бота", revoked=True)
        if frappe.db.exists(ACCOUNT, {"channel": doc.channel, "external_id": identity, "name": ["!=", name]}):
            raise bots.Failure("Бот уже зарегистрирован", revoked=True)
    except bots.Failure as exc:
        doc.verified = doc.enabled = 0
        return _failure(doc, exc)
    doc.provider_key = _key(doc.channel, identity)
    doc.external_id = identity
    doc.verified = 1
    doc.sync_failures = 0
    doc.error = None
    _store(doc)
    return _public(doc)


@post
def toggle(name, enabled):
    _admin()
    doc = _account(name, True)
    doc.enabled = _flag(enabled)
    if doc.enabled and not doc.verified:
        raise frappe.ValidationError("Сначала проверьте подключение")
    _store(doc)
    return _public(doc)


@post
def forget(name):
    _admin()
    doc = _account(name, True)
    doc.update(dict(enabled=0, verified=0, token=None, checked=None))
    _store(doc)
    remove_encrypted_password(ACCOUNT, name, "token")


def _key(dialog, mid):
    return sha256(json.dumps([dialog, mid]).encode()).hexdigest()


def _apply(account, event):
    if not event or event["sender"] == account.external_id:
        return
    peer = event.pop("peer")
    title = event.pop("title")
    filters = dict(account=account.name, peer=peer)
    # The account lock can follow an earlier consistent read under REPEATABLE READ.
    name = frappe.db.get_value(DIALOG, filters, "name", for_update=True)
    dialog = frappe.get_doc(DIALOG, name, for_update=True) if name else frappe.new_doc(DIALOG)
    if not name:
        dialog.update(filters)
        dialog.title = title
        _store(dialog)
    for field in ("stamp", "edited"):
        if event[field]:
            event[field] = site_time(event[field])
    key = _key(dialog.name, event["external_id"])
    existing = frappe.db.get_value(MESSAGE, {"event_key": key}, "name", for_update=True)
    if existing:
        doc = frappe.get_doc(MESSAGE, existing, for_update=True)
        if doc.direction != "in" or not event["edited"] or event["edited"] <= (doc.edited or doc.stamp):
            return
    else:
        doc = frappe.new_doc(MESSAGE)
        doc.update(dict(account=account.name, dialog=dialog.name, event_key=key,
                        direction="in", status="Получено"))
        dialog.unread = (dialog.unread or 0) + 1
    event["body"] = escape(event["body"], quote=False)
    if doc.blob:
        # An edit must never silently replace the verified copy.
        for field in ("source", "filename", "mime", "size", "attachment"):
            event.pop(field)
    else:
        doc.update(dict(source=None, filename=None, size=0, available=0, mime=None))
        messenger_files.incoming(event, account.channel)
    doc.update(event)
    _store(doc)
    if not dialog.last or event["stamp"] >= dialog.last:
        dialog.title, dialog.last = title, event["stamp"]
    _store(dialog)


@post
def sync(name):
    return _sync(_account(name, True))


def _sync(account):
    token = _ready(account)
    try:
        updates, cursor = bots.batch(account.channel, token, account.cursor)
        events = [bots.event(account.channel, event) for event in updates]
    except bots.Failure as exc:
        return _failure(account, exc)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return _failure(account, bots.Failure("Неверный формат обновления"))
    for event in events:
        _apply(account, event)
    account.cursor, account.synced, account.error = cursor, now_datetime(), None
    account.sync_failures = 0
    account.retry_at = None
    _store(account)
    return _public(account)


def _recover(name):
    # Same lock order as send(). A running sender either finishes first or observes UNKNOWN.
    _, _, doc = _message(name)
    if doc.direction == "out" and doc.status == PENDING:
        doc.status = UNKNOWN
        _store(doc)


def _poll(name):
    account = _account(name, True)
    if not account.enabled or not account.verified or (account.retry_at and account.retry_at > now_datetime()):
        return
    try:
        result = _sync(account)
    except Exception:
        # Roll back the entire batch, including any partial message writes, before recording the error.
        frappe.db.rollback()
        account = _account(name, True)
        if not account.enabled or not account.verified:
            return
        result = _failure(account, bots.Failure("Ошибка синхронизации"))
    if result["error"] and account.enabled:
        account.sync_failures = (account.sync_failures or 0) + 1
        if account.sync_failures >= 3:
            account.enabled = account.verified = 0
        else:
            delay = now_datetime() + timedelta(minutes=5 * account.sync_failures)
            account.retry_at = max(account.retry_at or delay, delay)
        _store(account)


def _scheduler_enabled():
    _admin()
    return (frappe.conf.get("saures_messenger_scheduler") == 1
            and not frappe.conf.get("maintenance_mode")
            and not frappe.conf.get("disable_scheduler") and not frappe.conf.get("pause_scheduler")
            and frappe.db.get_single_value("System Settings", "enable_scheduler"))


def _site_id():
    owner = frappe.conf.get("saures_local_owner")
    return sha256(owner.encode()).hexdigest() if owner else None


def tick():
    """The scheduled job only requests a poll. Redis never holds outgoing messages or tokens."""
    if not _scheduler_enabled():
        return
    site_id = _site_id()
    if site_id:
        frappe.enqueue("saures_crm.messenger.process_sync", queue=SYNC_QUEUE,
                       job_id="saures-messenger-sync", deduplicate=True,
                       site_id=site_id)


def process_sync(site_id):
    # A queued job may outlive permission to run or belong to a different site copy.
    if not _scheduler_enabled() or not site_id or site_id != _site_id():
        return
    stale = frappe.get_all(MESSAGE, filters={"direction": "out", "status": PENDING,
                           "stamp": ["<", now_datetime() - timedelta(minutes=5)]},
                           order_by="modified asc", limit=20, pluck="name")
    active = frappe.get_all(ACCOUNT, filters={"enabled": 1, "verified": 1},
                            or_filters=[["retry_at", "is", "not set"], ["retry_at", "<=", now_datetime()]],
                            order_by="modified asc", limit=10, pluck="name")
    for operation, doctype, names in ((_recover, MESSAGE, stale), (_poll, ACCOUNT, active)):
        for name in names:
            try:
                operation(name)
                frappe.db.commit()
            except Exception:
                frappe.db.rollback()
                frappe.logger("saures_messenger").warning("Messenger scheduled operation failed")
                # Rotate inaccessible rows without changing credentials, delivery or cursor.
                frappe.db.set_value(doctype, name, "modified", now_datetime())
                frappe.db.commit()


@post
def dialogs():
    result = []
    for account in accounts():
        rows = frappe.get_all(DIALOG, filters={"account": account["name"]},
                              fields=["name", "account", "title", "peer", "unread", "last", "cp"])
        for row in rows:
            if row.cp and not frappe.has_permission(api.CP, "read", row.cp):
                continue
            row.channel = account["channel"]
            result.append(row)
    return sorted(result, key=lambda row: row.last, reverse=True)


def _visible(row):
    for dt, field in (("CRM Lead", "lead"), ("CRM Deal", "deal"), ("CRM Task", "task")):
        if row.get(field) and not frappe.has_permission(dt, "read", row.get(field)):
            return False
    return True


@post
def thread(name, offset=0):
    _, dialog = _dialog(name, True)
    if not str(offset).isdigit() or int(offset) > 100000:
        raise frappe.ValidationError("Неверная страница")
    rows = []
    start = 0
    while len(rows) < int(offset) + 50:
        page = frappe.get_all(MESSAGE, filters={"dialog": name}, fields=FIELDS, start=start,
                              limit=50, order_by="stamp desc, creation desc, name desc")
        rows.extend(row for row in page if _visible(row))
        if len(page) < 50:
            break
        start += 50
    if not int(offset) and dialog.unread:
        dialog.unread = 0
        _store(dialog)
    page = rows[int(offset):int(offset) + 50]
    for row in page:
        row.body = unescape(row.body or "")
    return list(reversed(page))


@post
def bind(name, cp):
    _, dialog = _dialog(name, True)
    if dialog.cp:
        api.get_cp(dialog.cp, write=True)
    if cp:
        api.get_cp(cp, write=True)
    if cp != dialog.cp and any(frappe.db.exists(MESSAGE, {"dialog": name, field: ["is", "set"]})
                               for field in ("lead", "deal", "task")):
        raise frappe.ValidationError("Сначала проверьте связи сообщений")
    dialog.cp = cp or None
    _store(dialog)
    return dialog.name


@post
def link(name, doctype, target):
    _, dialog, doc = _message(name)
    if not _visible(doc):
        raise frappe.PermissionError
    if doctype not in tasks.SALES or not dialog.cp or doc.task:
        raise frappe.ValidationError("Проверьте контрагента и задачу")
    cp = api.get_cp(dialog.cp, write=True)
    field = "lead" if doctype == "CRM Lead" else "deal"
    if doc.get(field):
        api.native_match(doctype, doc.get(field), cp, write=True)
    if target:
        api.native_match(doctype, target, cp, write=True)
        ensure_active(doctype, target)
    doc.set(field, target or None)
    _store(doc)
    return doc.name


@post
def task(name, title, due_date=""):
    account, dialog, doc = _message(name)
    if not dialog.cp or not _visible(doc):
        raise frappe.PermissionError
    if not doc.task:
        key = str(uuid5(NAMESPACE_URL, "saures:message:" + name))
        doc.task = api.create_task(dialog.cp, title, assigned_to=account.employee,
                                   due_date=due_date, request_id=key)["name"]
        _store(doc)
    frappe.get_doc("CRM Task", doc.task).check_permission("read")
    return str(doc.task)


@post
def history(doctype, name):
    _user()
    if doctype not in (api.CP, *tasks.SALES):
        raise frappe.PermissionError
    frappe.get_doc(doctype, name).check_permission("read")
    result = []
    titles = {a["name"]: a["title"] for a in accounts()}
    for dialog in dialogs():
        if doctype == api.CP and dialog.cp != name:
            continue
        filters = {"dialog": dialog.name}
        if doctype != api.CP:
            filters["lead" if doctype == "CRM Lead" else "deal"] = name
        for row in frappe.get_all(MESSAGE, filters=filters, fields=FIELDS, limit=50, order_by="stamp desc"):
            if _visible(row):
                row.body = unescape(row.body or "")
                row.update(channel=dialog.channel, account=titles[dialog.account],
                           title=dialog.title, dialog=dialog.name)
                result.append(row)
    return sorted(result, key=lambda row: row.stamp, reverse=True)[:50]


def _result(doc):
    return {"name": doc.name, "status": doc.status}


@post
def reconcile(name, decision):
    """Record the operator's observation without inferring provider acceptance or resending."""
    _, _, doc = _message(name)
    if not _visible(doc) or frappe.session.user not in ("Administrator", doc.actor):
        raise frappe.PermissionError
    if not isinstance(decision, str) or decision not in REVIEWED:
        raise frappe.ValidationError("Укажите результат сверки")
    if doc.direction != "out" or not doc.operation or doc.status not in (UNKNOWN, REVIEWED[decision]):
        raise api.SauresConflict("Отправка не ожидает сверки")
    if doc.status == UNKNOWN:
        doc.status = REVIEWED[decision]
        _store(doc)
    return _result(doc)


def _attachment(name, preview_page=None):
    account, _, doc = _message(name)
    if not _visible(doc):
        raise frappe.PermissionError
    if preview_page is not None and (doc.mime not in ("application/pdf", "video/mp4", "video/webm")
                                     or (doc.mime != "application/pdf" and preview_page != 1)):
        raise frappe.ValidationError("Предпросмотр недоступен")
    if not doc.blob:
        if not doc.available or not doc.source:
            raise frappe.ValidationError("Вложение недоступно")
        file = messenger_files.fetch(doc, account.channel, _ready(account))
        messenger_files.save(doc, file)
        _store(doc)
    return doc


@post
def download(name):
    return messenger_files.response(_attachment(name))


@post
def preview_attachment(name, page=1):
    if not re.fullmatch(r"[1-9][0-9]{0,2}", str(page)) or int(page) > 500:
        raise frappe.ValidationError("Недопустимый номер страницы")
    return messenger_files.preview(_attachment(name, preview_page=int(page)), int(page))


@post
def send(name, body, operation, reply="", filename="", content=""):
    account, dialog = _dialog(name, True)
    operation = api.parse(api.request_key, operation)
    file = messenger_files.outgoing(filename, content)
    if (not isinstance(body, str) or not (body.strip() or file) or len(body) > 4000
            or "\x00" in body or (file and account.channel == "Telegram" and len(body) > 1024)):
        raise frappe.ValidationError("Введите текст до 4000 символов")
    stored = escape(body, quote=False)
    old = frappe.db.get_value(MESSAGE, {"operation": operation}, "name", for_update=True)
    if old:
        doc = frappe.get_doc(MESSAGE, old, for_update=True)
        if (doc.dialog, doc.body, doc.reply or "", doc.actor) != (name, stored, reply, frappe.session.user):
            raise api.SauresConflict("Конфликт операции")
        if (doc.filename or "") != filename or (doc.sha or "") != (sha256(file[1]).hexdigest() if file else ""):
            raise api.SauresConflict("Содержимое вложения изменилось")
        return _result(doc)
    token = _ready(account)
    if reply:
        parent = frappe.get_doc(MESSAGE, reply)
        if parent.dialog != name or not parent.external_id or not _visible(parent):
            raise frappe.PermissionError
    if account.last_send and now_datetime() < account.last_send + timedelta(seconds=1):
        raise frappe.ValidationError("Подождите секунду")
    if frappe.db.get_value(MESSAGE, {"dialog": name, "status": ["in", [PENDING, UNKNOWN]]},
                           "name", for_update=True):
        raise frappe.ValidationError("Проверьте результат предыдущей отправки")
    doc = frappe.new_doc(MESSAGE)
    doc.update(dict(dialog=name, account=account.name, operation=operation, body=stored, reply=reply,
                    actor=frappe.session.user, direction="out", stamp=now_datetime(), status=PENDING))
    _store(doc)
    if file:
        doc.attachment = "document" if account.channel == "Telegram" else "file"
        messenger_files.save(doc, file)
        _store(doc)
    account.last_send = dialog.last = doc.stamp
    _store(account)
    _store(dialog)
    # Durable reservation precedes the only provider call. A crash leaves a blocked operation.
    old_cp = dialog.cp
    frappe.db.commit()
    account, dialog, doc = _message(doc.name)
    if doc.status != PENDING:
        return _result(doc)
    if (dialog.cp != old_cp or not account.enabled or not account.verified
            or account.get_password("token") != token):
        doc.status = "Отменено"
        _store(doc)
        return _result(doc)
    if reply:
        parent = frappe.get_doc(MESSAGE, reply, for_update=True)
        if parent.dialog != name or not parent.external_id or not _visible(parent):
            raise frappe.PermissionError
    try:
        if file:
            file = (doc.filename, messenger_files.read(doc), doc.mime)
        mid = bots.transmit(account.channel, token, dialog.peer, body, parent.external_id if reply else "", file)
        doc.external_id = mid
        doc.event_key = _key(name, mid)
        doc.status = "Принято провайдером"
    except bots.Failure as exc:
        doc.status = "Ошибка отправки" if exc.rejected else UNKNOWN
        _failure(account, exc)
    except Exception:
        doc.status = UNKNOWN
    _store(doc)
    return _result(doc)
