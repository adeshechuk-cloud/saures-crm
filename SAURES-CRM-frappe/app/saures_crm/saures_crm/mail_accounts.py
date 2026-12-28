"""Owner-managed Email Accounts and per-mailbox access and sync controls."""

from contextvars import ContextVar
from datetime import date, timedelta
from email.headerregistry import Address
from html import escape, unescape
import json
import re
from uuid import uuid4

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import now_datetime
from frappe.utils.password import set_encrypted_password

from .integration_log import post
from . import mail_transport
from .counterparty.api import STAFF, site_gate

ACCOUNT = "Email Account"
_saving = ContextVar("saures_email_account_write", default=None)


def ensure_schema():
    fields = {
        "title": "Data", "sender": "Data", "responsible": "Link",
        "enabled": "Check", "disabled": "Check", "sync": "Check",
        "history": "Data", "since": "Date", "uid": "Data", "validity": "Data",
        "checked_at": "Datetime", "last_sync": "Datetime",
        "imap_result": "Data", "smtp_result": "Data", "errors": "Long Text",
    }
    create_custom_fields({ACCOUNT: [
        dict(fieldname="saures_" + key, label="SAURES " + key, fieldtype=kind,
             options="User" if kind == "Link" else None, hidden=1, no_copy=1,
             read_only=1, insert_after="email_account_name")
        for key, kind in fields.items()
    ]})


def guard(doc, method, *args, **kwargs):
    if (doc.doctype != ACCOUNT or _saving.get() is not doc
            or doc.enable_incoming or doc.enable_outgoing or doc.service or doc.domain):
        frappe.throw("Используйте настройки интеграций", frappe.PermissionError)


def _admin():
    if site_gate(write=True) != "Administrator":
        frappe.throw("Настройки доступны владельцу", frappe.PermissionError)


def _staff(user):
    if (not user or user == "Guest"
            or not frappe.db.exists("User", {"name": user, "enabled": 1, "user_type": "System User"})
            or not STAFF.intersection(frappe.get_roles(user))):
        frappe.throw("Требуется действующий сотрудник CRM", frappe.PermissionError)


def _verified(doc):
    return bool(doc.password and doc.saures_imap_result == doc.saures_smtp_result == "OK")


def account(name, active=True, lock=False):
    user = site_gate(write=True)
    if not isinstance(name, str) or not name:
        frappe.throw("Укажите почтовый ящик")
    doc = frappe.get_doc(ACCOUNT, name, for_update=lock)
    if (not doc.saures_responsible or doc.enable_incoming or doc.enable_outgoing
            or (user != "Administrator" and user != doc.saures_responsible)):
        frappe.throw("Нет доступа к почтовому ящику", frappe.PermissionError)
    if active:
        _staff(doc.saures_responsible)
        if not (doc.saures_enabled and _verified(doc)):
            frappe.throw("Почтовый ящик отключён")
    return doc


def _status(doc):
    if doc.saures_disabled:
        return "disabled"
    if not doc.password:
        return "unconfigured"
    if _verified(doc):
        return "connected"
    return "error" if doc.saures_imap_result or doc.saures_smtp_result else "unchecked"


def _public(doc):
    result = dict(name=doc.name, title=doc.saures_title, email=doc.email_id,
                  sender=doc.saures_sender, signature=unescape(doc.signature or ""),
                  enabled=bool(doc.saures_enabled), sync=bool(doc.saures_sync),
                  status=_status(doc), last_sync=doc.saures_last_sync, verified=_verified(doc))
    if frappe.session.user == "Administrator":
        result.update(imap_host=doc.email_server, imap_port=int(doc.incoming_port),
                      smtp_host=doc.smtp_server, smtp_port=int(doc.smtp_port),
                      login=doc.login_id or doc.email_id, responsible=doc.saures_responsible,
                      has_password=bool(doc.password), history=doc.saures_history or "",
                      checked_at=doc.saures_checked_at, imap_result=doc.saures_imap_result or "",
                      smtp_result=doc.saures_smtp_result or "", errors=json.loads(doc.saures_errors or "[]"))
    return result


@post
def list_accounts():
    user = site_gate(write=True)
    filters = {"saures_responsible": ("is", "set")}
    if user != "Administrator":
        _staff(user)
        filters["saures_responsible"] = user
    return [_public(account(name, active=False))
            for name in frappe.get_all(ACCOUNT, filters=filters, pluck="name", order_by="creation")]


def _text(value, limit=140):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or not value.isprintable():
        frappe.throw("Неверное значение настройки")
    return value.strip()


def _flag(value):
    if value not in (0, 1, "0", "1"):
        frappe.throw("Неверный переключатель")
    return int(value)


def _cancel(doc):
    from .mail import cancel_queued

    cancel_queued(doc.name)
    doc.saures_enabled = doc.saures_sync = 0


@post
def save(title, email, sender, imap_host, imap_port, smtp_host, smtp_port, login, responsible,
         signature="", password="", name="", clear_password=0):
    _admin()
    title = _text(title)
    sender = _text(sender)
    email = _text(email).lower()
    login = _text(login)
    responsible = _text(responsible)
    _staff(responsible)
    if (not re.fullmatch(r"[\w .()\-]+", title) or any(char in sender for char in "<>")
            or not email.isascii() or not login.isascii() or any(char in login for char in "<>")):
        frappe.throw("Неверное имя, адрес или логин")
    try:
        if not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9.-]+", email):
            raise ValueError
        if Address(addr_spec=email).addr_spec != email or "." not in email.split("@")[-1]:
            raise ValueError
        imap_port = int(str(imap_port))
        smtp_port = int(str(smtp_port))
        imap_host = _text(imap_host, 253).lower()
        smtp_host = _text(smtp_host, 253).lower()
        mail_transport.validate_host(imap_host, imap_port, "IMAP")
        mail_transport.validate_host(smtp_host, smtp_port, "SMTP")
    except (ValueError, TypeError, mail_transport.MailError):
        frappe.throw("Проверьте адрес ящика, серверы и порты")
    if not isinstance(signature, str) or len(signature) > 4000 or "\x00" in signature:
        frappe.throw("Неверная подпись")
    clear_password = _flag(clear_password)
    if (not isinstance(password, str) or len(password) > 1024 or not password.isascii()
            or (password and (clear_password or not password.isprintable() or not password.strip()))):
        frappe.throw("Неверный пароль приложения")

    if name:
        doc = account(name, active=False, lock=True)
        if doc.email_id != email:
            frappe.throw("Для другого адреса добавьте отдельный почтовый ящик")
    else:
        # Serialize first-time configuration across concurrent owner requests.
        frappe.db.get_value("User", "Administrator", "name", for_update=True)
        if frappe.db.get_value(ACCOUNT, {"email_id": email}, "name", for_update=True):
            frappe.throw("Этот почтовый ящик уже добавлен")
        doc = frappe.new_doc(ACCOUNT)
        # Frappe records the document name in Version and other diagnostic logs.
        doc.email_account_name = "mail-" + uuid4().hex

    settings = dict(email_id=email, login_id_is_different=1, login_id=login,
                    email_server=imap_host, incoming_port=str(imap_port),
                    smtp_server=smtp_host, smtp_port=str(smtp_port),
                    saures_responsible=responsible, use_imap=1, auth_method="Basic",
                    use_ssl=int(imap_port == 993), use_starttls=int(imap_port == 143),
                    use_ssl_for_outgoing=int(smtp_port == 465), use_tls=int(smtp_port == 587),
                    validate_ssl_certificate=1, enable_incoming=0, enable_outgoing=0)
    if name and doc.password and not (password or clear_password) and (
            doc.email_server != imap_host or doc.smtp_server != smtp_host or doc.login_id != login):
        frappe.throw("При изменении сервера или логина введите пароль приложения заново")
    if name and (doc.email_server != imap_host or doc.login_id != login or doc.incoming_port != str(imap_port)):
        doc.saures_history = doc.saures_validity = doc.saures_since = doc.saures_last_sync = None
        doc.saures_uid = None
    if name and (password or clear_password or any(doc.get(k) != v for k, v in settings.items())):
        _cancel(doc)
        doc.saures_imap_result = doc.saures_smtp_result = None
        doc.saures_disabled = 0
    doc.update(settings)
    doc.saures_title = title
    doc.saures_sender = sender
    doc.add_signature = int(bool(signature))
    doc.signature = escape(signature, quote=False)
    if password:
        doc.password = "********"
    elif clear_password:
        doc.password = None
    token = _saving.set(doc)
    try:
        doc.save()
    finally:
        _saving.reset(token)
    if password:
        try:
            set_encrypted_password(ACCOUNT, doc.name, password)
        except Exception:
            raise frappe.ValidationError("Не удалось сохранить пароль приложения") from None
    elif clear_password:
        from frappe.utils.password import remove_encrypted_password
        remove_encrypted_password(ACCOUNT, doc.name)
    return _public(doc)


def log_error(doc, operation, category, retries=0, *, uid=None, validity=None):
    """Keep a bounded per-account history with fixed categories, never raw exceptions."""
    if operation not in ("IMAP", "SMTP", "check", "sync", "send", "receive", "outbox", "inbox"):
        operation = "mail"
    if isinstance(category, Exception):
        category = mail_transport.error_message(category)
    elif category not in ("timeout", "auth", "tls", "dns", "network", "protocol", "rejected",
                          "unknown", "uncertain", "attachment", "uidvalidity", "disabled"):
        category = "Ошибка операции"
    entries = json.loads(doc.saures_errors or "[]")
    entries.insert(0, dict(time=now_datetime().isoformat(timespec="seconds"), operation=operation,
                           category=category, retries=int(retries), status="error"))
    if uid is not None:
        entries[0].update(uid=int(uid), validity=int(validity))
    doc.db_set("saures_errors", json.dumps(entries[:30], ensure_ascii=False))


def _inbox(doc):
    with mail_transport.imap(doc) as client:
        if client.select("INBOX", readonly=True)[0] != "OK":
            raise mail_transport.MailError("Нет доступа к папке INBOX")
        result, lines = client.status("INBOX", "(UIDNEXT UIDVALIDITY)")
        if result == "OK" and lines and lines[0]:
            values = dict(re.findall(rb"\b(UIDNEXT|UIDVALIDITY) (\d+)\b", lines[0].upper()))
            if len(values) == 2 and all(0 < int(n) <= 4294967295 for n in values.values()):
                return int(values[b"UIDNEXT"]) - 1, values[b"UIDVALIDITY"].decode("ascii")
        raise mail_transport.MailError("Сервер не вернул UIDNEXT и UIDVALIDITY")


@post
def check(name):
    _admin()
    doc = account(name, active=False, lock=True)
    if not doc.password:
        frappe.throw("Укажите пароль приложения")
    for protocol in ("IMAP", "SMTP"):
        try:
            if protocol == "IMAP":
                _inbox(doc)
            else:
                with mail_transport.smtp(doc) as client:
                    if client.noop()[0] != 250:
                        raise mail_transport.MailError("Сервер SMTP отклонил проверку")
            result = "OK"
        except Exception as exc:
            result = mail_transport.error_message(exc)
            log_error(doc, protocol, exc)
        doc.set("saures_" + protocol.lower() + "_result", result)
    if _verified(doc):
        doc.saures_checked_at = now_datetime()
    else:
        _cancel(doc)
    doc.db_set({key: doc.get(key) for key in (
        "saures_checked_at", "saures_imap_result", "saures_smtp_result", "saures_enabled", "saures_sync"
    )})
    return _public(doc)


def _initial_history(doc, history, confirm_all):
    today = now_datetime().date()
    since = None
    if history == "new":
        try:
            doc.saures_uid, doc.saures_validity = _inbox(doc)
        except Exception as exc:
            log_error(doc, "IMAP", exc)
            _cancel(doc)
            doc.db_set({"saures_enabled": 0, "saures_sync": 0,
                        "saures_imap_result": mail_transport.error_message(exc)})
            return False
    elif history == "all" and _flag(confirm_all):
        pass
    elif history in ("7", "30", "90"):
        since = today - timedelta(days=int(history))
    elif isinstance(history, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", history):
        try:
            since = date.fromisoformat(history)
        except ValueError:
            frappe.throw("Неверная дата начала истории")
        if since < date(1970, 1, 1) or since > today:
            frappe.throw("Неверная дата начала истории")
    else:
        frappe.throw("Выберите период истории и подтвердите полную загрузку")
    doc.db_set({"saures_history": history, "saures_since": since,
                "saures_uid": doc.saures_uid, "saures_validity": doc.saures_validity})
    return True


@post
def toggle(name, enabled, sync=0, history="", confirm_all=0):
    _admin()
    doc = account(name, active=False, lock=True)
    enabled, sync = _flag(enabled), _flag(sync)
    if not enabled:
        _cancel(doc)
        sync = 0
    else:
        _staff(doc.saures_responsible)
        if not _verified(doc):
            frappe.throw("Сначала проверьте IMAP и SMTP")
        if sync and not doc.saures_history and not _initial_history(doc, history, confirm_all):
            return _public(doc)
    doc.db_set({"saures_enabled": enabled, "saures_disabled": 1 - enabled, "saures_sync": sync})
    return _public(doc)
