"""Account-scoped correspondence on Frappe Communication, File and Email Queue."""
import base64
import hashlib
import re
from email.message import EmailMessage
from email.parser import BytesParser
from email.policy import SMTP
from email.utils import formatdate, formataddr
from html import escape
from pathlib import Path
from smtplib import SMTPResponseException
from uuid import UUID

import frappe
from frappe.utils import now_datetime, validate_email_address

from .integration_log import post
from . import antivirus, mail_accounts, mail_transport
from .fields import _lock_name
from .counterparty.api import CP, internal_write, site_gate
from .counterparty.archive import ensure_active
from .counterparty.install import LINK

COMM = "Communication"
MESSENGER_FILE = "Saures Messenger Message"
QUEUE = "Email Queue"
TARGETS = {CP: "display_name", "CRM Lead": "lead_name", "CRM Deal": "custom_saures_project"}
MAX_FILES = 5 * 1024 * 1024
BATCH = 20


def ensure_schema():
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

    mail_accounts.ensure_schema()
    fields = []
    for name, kind in (("key", "Data"), ("phase", "Data"), ("thread", "Data"),
                       ("references", "Small Text"), ("digest", "Data"),
                       ("validity", "Data"), ("cp", "Data"), ("ref_type", "Data"),
                       ("ref_name", "Data"), ("links", "Long Text")):
        fields.append(dict(fieldname="saures_" + name, label="SAURES " + name, fieldtype=kind,
                           insert_after="message_id", hidden=1, read_only=1, no_copy=1,
                           unique=int(name == "key"), search_index=int(name in ("thread", "digest"))))
    create_custom_fields({COMM: fields}, update=True)
    if not frappe.db.get_column_index("tabCommunication", "saures_key", unique=True):
        raise RuntimeError("Missing mail idempotency index")


class AccountGuard:
    """Native service endpoints must never bypass the pinned transport."""
    def on_update(self):
        self.clear_cache()

    def get_frappe_mail_client(self, *args, **kwargs):
        raise frappe.PermissionError

    def get_incoming_server(self, *args, **kwargs):
        raise frappe.PermissionError

    def get_smtp_server(self, *args, **kwargs):
        raise frappe.PermissionError

    def receive(self, *args, **kwargs):
        raise frappe.PermissionError


class CommunicationGuard:
    def onload(self):
        if not self.saures_key:
            super().onload()

    def set_timeline_links(self):
        if not self.saures_key:
            super().set_timeline_links()

    def parse_email_for_timeline_links(self):
        if not self.saures_key:
            super().parse_email_for_timeline_links()


class QueueGuard:
    def send(self, *args, **kwargs):
        if managed(self):
            raise frappe.PermissionError
        return super().send(*args, **kwargs)

    def update_status(self, *args, **kwargs):
        if not managed(self):
            return super().update_status(*args, **kwargs)


class FileGuard:
    def is_downloadable(self):
        return not managed(self) and super().is_downloadable()

    def validate_private_file_access(self):
        if self.file_url and frappe.db.exists("File", {"file_url": self.file_url,
                                                        "attached_to_doctype": ["in", [COMM, "CRM Call Log", MESSENGER_FILE]]}):
            raise frappe.PermissionError
        return super().validate_private_file_access()


@frappe.whitelist()
def block_native(**kwargs):
    raise frappe.PermissionError


def managed(doc):
    if doc.doctype == COMM:
        return doc.get("saures_key") or frappe.db.get_value(COMM, doc.name, "saures_key")
    if doc.doctype == QUEUE:
        return doc.communication and frappe.db.get_value(COMM, doc.communication, "saures_key")
    if doc.doctype == "File":
        if doc.attached_to_doctype == MESSENGER_FILE:
            return True
        if doc.attached_to_doctype == "CRM Call Log":
            return str(doc.attached_to_name or "").startswith("WC-")
        return doc.attached_to_doctype == COMM and frappe.db.get_value(
            COMM, doc.attached_to_name, "saures_key")
    return True


def native_permission(doc, ptype=None, user=None, **kwargs):
    return not managed(doc)


def native_query(user=None, doctype=None):
    if (user or frappe.session.user) == "Administrator":
        return ""
    if doctype in ("Email Account", "Email Domain", QUEUE):
        return "1=0"
    if doctype == COMM:
        return "COALESCE(`tabCommunication`.saures_key, '') = ''"
    if doctype == "File":
        return """COALESCE(`tabFile`.attached_to_doctype, '') != 'Saures Messenger Message'
                  AND NOT (COALESCE(`tabFile`.attached_to_doctype, '') = 'CRM Call Log' AND
                  LEFT(COALESCE(`tabFile`.attached_to_name, ''), 3) = 'WC-')
                  AND NOT EXISTS (SELECT 1 FROM `tabCommunication` m
                  WHERE `tabFile`.attached_to_doctype = 'Communication'
                    AND m.name = `tabFile`.attached_to_name AND m.saures_key != '')"""
    raise frappe.PermissionError


def protect_share(doc, method=None):
    if doc.share_doctype in (COMM, QUEUE, "Email Account", "Email Domain", "File"):
        if managed(frappe.get_doc(doc.share_doctype, doc.share_name)):
            raise frappe.PermissionError


def protect(doc, method=None, *args, **kwargs):
    if doc.doctype == "File" and doc.is_new() and doc.attached_to_doctype in ("CRM Call Log", MESSENGER_FILE):
        from .telephony import _writing
        if _writing.get() is doc:
            return
    if frappe.flags.get("saures_mail_write"):
        return
    previous = doc.get_doc_before_save()
    if previous:
        protect(previous)
    if managed(doc):
        raise frappe.PermissionError


def target(doctype, name, write=False, user=None):
    if not doctype and not name:
        return
    if doctype not in TARGETS or not name:
        raise frappe.ValidationError("Выберите карточку")
    ensure_active(doctype, name)
    doc = frappe.get_doc(doctype, name)
    if not doc.has_permission("write" if write else "read", user=user):
        raise frappe.PermissionError
    if doctype != CP:
        ensure_active(CP, doc.get(LINK))
    return doc


@post
def lookup(doctype, search=""):
    site_gate(True)
    if doctype not in TARGETS:
        raise frappe.PermissionError
    title = TARGETS[doctype]
    rows = frappe.get_list(doctype, fields=["name", title], limit=40,
                           or_filters={"name": ["like", "%" + search + "%"],
                                       title: ["like", "%" + search + "%"]})
    return [dict(name=r.name, title=r.get(title) or r.name) for r in rows]


def get_mail(id, lock=False):
    site_gate(True)
    doc = frappe.get_doc(COMM, id, for_update=lock)
    if not doc.saures_key:
        raise frappe.PermissionError
    mail_accounts.account(doc.email_account, active=False)
    target(doc.saures_ref_type, doc.saures_ref_name)
    return doc


def files(doc):
    return frappe.get_all("File", filters={"attached_to_doctype": COMM,
                          "attached_to_name": doc.name, "is_private": 1},
                          fields=["name", "file_name as filename", "file_size as size"])


def row(doc):
    return dict(name=doc.name, account=doc.email_account, subject=doc.subject,
                sender=doc.sender, recipients=doc.recipients, cc=doc.cc, bcc=doc.bcc,
                body=doc.text_content, date=str(doc.communication_date), status=doc.saures_phase,
                seen=doc.seen, doctype=doc.saures_ref_type, reference=doc.saures_ref_name,
                reply_to=doc.in_reply_to, message_id=doc.message_id, thread=doc.saures_thread,
                counterparty=doc.saures_cp,
                operation=doc.saures_key if doc.saures_phase == "Draft" else None, files=files(doc))


@post
def list_mail(account="", search="", folder="", doctype="", name="", thread="", offset=0, id=""):
    site_gate(True)
    accounts = [account] if account else [a["name"] for a in mail_accounts.list_accounts()]
    if not accounts:
        return []
    if account:
        mail_accounts.account(account, active=False)
    filters = {"email_account": ["in", accounts], "saures_key": ["is", "set"]}
    if id:
        filters["name"] = id
    if thread:
        filters["saures_thread"] = thread
    if folder == "Unread":
        filters.update(seen=0, saures_phase="Received")
    elif folder:
        filters["saures_phase"] = ["!=", "Received"] if folder == "Outgoing" else folder
    if doctype or name:
        target(doctype, name)
        filters.update(saures_ref_type=doctype, saures_ref_name=name)
        if doctype == CP:
            filters.pop("saures_ref_type")
            filters.pop("saures_ref_name")
            filters["saures_cp"] = name
    terms = {field: ["like", "%" + search + "%"] for field in ("subject", "sender", "recipients", "text_content")} if search else None
    ids = frappe.get_all(COMM, filters=filters, or_filters=terms, pluck="name",
                         order_by="communication_date desc, name desc", limit=50, start=max(0, int(offset)))
    result = []
    for id in ids:
        try:
            result.append(row(get_mail(id)))
        except frappe.PermissionError:
            frappe.clear_last_message()
    return result


def set_target(doc, doctype, name, write=True):
    ref = target(doctype, name, write, user=doc.owner if not write else None)
    doc.saures_ref_type = doctype or None
    doc.saures_ref_name = name or None
    doc.saures_cp = (name if doctype == CP else ref.get(LINK)) if ref else None


@post
def link(id, doctype, name):
    doc = get_mail(id, lock=True)
    if doc.saures_phase in ("Queued", "Sending"):
        raise frappe.ValidationError("Письмо обрабатывается")
    target(doc.saures_ref_type, doc.saures_ref_name, True)
    previous = (doc.saures_ref_type, doc.saures_ref_name)
    set_target(doc, doctype, name)
    if previous != (doctype, name):
        history = frappe.parse_json(doc.saures_links or "[]")
        history.append([str(now_datetime()), frappe.session.user, *previous, doctype, name])
        doc.saures_links = frappe.as_json(history)
        with internal_write("saures_mail_write"):
            doc.save(ignore_permissions=True)
    return row(doc)


@post
def read(id):
    doc = get_mail(id, lock=True)
    if not doc.seen:
        doc.db_set("seen", 1, notify=False)
    return row(doc)


def addresses(value):
    if not isinstance(value, str) or len(value) > 2000 or re.search(r"[\r\n\x00]", value):
        raise frappe.ValidationError("Неверный адрес")
    items = [v.strip() for v in value.replace(";", ",").split(",") if v.strip()]
    for email in items:
        if not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_\x60{|}~-]+@[A-Za-z0-9.-]+", email):
            raise frappe.ValidationError("Неверный адрес")
        validate_email_address(email, throw=True)
    return ", ".join(items)


def content(doc, subject, body):
    if (not isinstance(subject, str) or not isinstance(body, str) or len(subject) > 140
            or len(body) > 100000 or re.search(r"[\x00-\x1f]", subject) or "\x00" in body):
        raise frappe.ValidationError("Проверьте тему и размер письма")
    doc.subject = subject
    doc.text_content = body
    doc.content = escape(body).replace("\n", "<br>") or " "


def new_mail(account, key, phase):
    return frappe.get_doc(dict(doctype=COMM, communication_type="Communication",
                               communication_medium="Email", email_account=account.name,
                               saures_key=key, saures_phase=phase, communication_date=now_datetime(),
                               sent_or_received="Received" if phase == "Received" else "Sent",
                               seen=int(phase != "Received")))


@post
def draft(operation, account, recipients="", cc="", bcc="", subject="", body="",
          doctype="", name="", reply_to=""):
    box = mail_accounts.account(account, lock=True)
    try:
        key = str(UUID(operation))
    except (ValueError, TypeError, AttributeError):
        raise frappe.ValidationError("Неверный ключ операции") from None
    existing = frappe.db.get_value(COMM, {"saures_key": key}, "name", for_update=True)
    doc = get_mail(existing, lock=True) if existing else new_mail(box, key, "Draft")
    if doc.email_account != box.name or (existing and doc.owner != frappe.session.user):
        raise frappe.PermissionError
    if doc.saures_phase != "Draft":
        return row(doc)
    if reply_to:
        parent = get_mail(reply_to)
        if parent.email_account != box.name or parent.saures_phase not in ("Sent", "Received"):
            raise frappe.ValidationError("Проверьте исходное письмо")
        if not doctype and not name:
            doctype, name = parent.saures_ref_type, parent.saures_ref_name
        doc.in_reply_to = parent.name
        doc.saures_thread = parent.saures_thread
        doc.saures_references = references(parent)
    else:
        doc.in_reply_to = None
        doc.saures_thread = key
        doc.saures_references = ""
    set_target(doc, doctype, name)
    doc.sender = box.email_id
    doc.sender_full_name = box.saures_sender
    doc.recipients, doc.cc, doc.bcc = map(addresses, (recipients, cc, bcc))
    content(doc, subject, body)
    with internal_write("saures_mail_write"):
        doc.save(ignore_permissions=True)
    return row(doc)


def references(parent):
    return " ".join((parent.saures_references or "").split()[-10:] + [(parent.message_id or "").strip("<>")]).strip()


def check_attachments(attachments, total=0):
    # Validate the whole batch before Frappe writes any private files to disk.
    for filename, raw in attachments:
        if (not isinstance(filename, str) or not re.fullmatch(r"[\w .()-]{1,120}", filename)
                or filename.startswith(".") or filename.endswith((" ", ".")) or not raw
                or re.search(r"\.(?:html?|svg|js|exe|cmd|bat|sh|ps1|com|scr|jar|vbs|lnk)$", filename, re.I)
                or total + len(raw) > MAX_FILES):
            raise frappe.ValidationError("Недопустимое имя, тип или размер вложения")
        total += len(raw)
        antivirus.scan(raw)


def store_attachments(doc, attachments):
    with internal_write("saures_mail_write"):
        for filename, raw in attachments:
            frappe.get_doc(dict(doctype="File", file_name=filename, is_private=1, content=raw,
                                attached_to_doctype=COMM, attached_to_name=doc.name)).insert(ignore_permissions=True)
    doc.db_set("has_attachment", 1, notify=False)


def save_attachment(doc, filename, raw):
    attachments = [(filename, raw)]
    check_attachments(attachments, sum(f.size for f in files(doc)))
    store_attachments(doc, attachments)


@post
def attach(id, filename, content):
    doc = get_mail(id, lock=True)
    if doc.saures_phase != "Draft" or doc.owner != frappe.session.user:
        raise frappe.PermissionError
    if not isinstance(content, str) or len(content) > 4 * ((MAX_FILES + 2) // 3):
        raise frappe.ValidationError("Слишком большой файл")
    try:
        data = base64.b64decode(content, validate=True)
    except ValueError:
        raise frappe.ValidationError("Неверный формат файла") from None
    if any(f.filename == filename and attachment(doc, f.name)[1] == data for f in files(doc)):
        return row(doc)
    save_attachment(doc, filename, data)
    return row(doc)


def attachment(doc, file):
    if file not in {f.name for f in files(doc)}:
        raise frappe.PermissionError
    item = frappe.get_doc("File", file)
    if not item.file_url.startswith("/private/files/") or item.file_size > MAX_FILES:
        raise frappe.PermissionError
    item.validate_file_path()
    with Path(item.get_full_path()).open("rb") as stream:
        raw = stream.read(MAX_FILES + 1)
    antivirus.scan(raw)
    return item.file_name, raw


@post
def download(id, file):
    filename, data = attachment(get_mail(id), file)
    return dict(filename=filename, content=base64.b64encode(data).decode("ascii"))


def outgoing(doc, box):
    message = EmailMessage(policy=SMTP)
    message["From"] = formataddr((box.saures_sender, box.email_id))
    message["To"] = doc.recipients
    if doc.cc:
        message["Cc"] = doc.cc
    message["Subject"] = doc.subject
    message["Message-ID"] = doc.message_id
    message["Date"] = formatdate(usegmt=True)
    if doc.in_reply_to:
        parent = get_mail(doc.in_reply_to)
        if parent.message_id:
            message["In-Reply-To"] = parent.message_id
            message["References"] = " ".join(f"<{mid}>" for mid in doc.saures_references.split())
    message.set_content(doc.text_content or "", cte="quoted-printable")
    for file in files(doc):
        filename, data = attachment(doc, file.name)
        message.add_attachment(data, maintype="application", subtype="octet-stream", filename=filename)
    return message.as_string()


@post
def send(id):
    original = get_mail(id)
    box = mail_accounts.account(original.email_account, lock=True)
    doc = get_mail(id, lock=True)
    if doc.owner != frappe.session.user or doc.saures_phase == "Received":
        raise frappe.PermissionError
    if doc.saures_phase != "Draft":
        return row(doc)
    if doc.sender != box.email_id or not doc.recipients or not doc.subject:
        raise frappe.ValidationError("Укажите получателя и тему")
    target(doc.saures_ref_type, doc.saures_ref_name, True)
    recipients = list(dict.fromkeys(doc.to_list() + doc.cc_list() + doc.bcc_list()))
    if len(recipients) > 50:
        raise frappe.ValidationError("Слишком много адресатов")
    signature = mail_accounts._public(box)["signature"]
    body = doc.text_content or ""
    if signature and not body.endswith(signature):
        content(doc, doc.subject, body + "\n\n" + signature)
    doc.message_id = f"<{doc.saures_key}@{box.email_id.split('@')[-1]}>"
    doc.saures_phase = "Queued"
    doc.delivery_status = "Scheduled"
    doc.communication_date = now_datetime()
    with internal_write("saures_mail_write"):
        doc.save(ignore_permissions=True)
        queue = frappe.new_doc(QUEUE)
        queue.update(dict(sender=box.email_id, subject=doc.subject, email_account=box.name,
                          communication=doc.name, message=outgoing(doc, box), status="Not Sent",
                          message_id=doc.message_id.strip("<>"), add_unsubscribe_link=0,
                          send_after="2099-12-31 23:59:59"))
        queue.set_recipients(recipients)
        queue.insert(ignore_permissions=True)
    return row(doc)


def finish(queue, phase):
    status = "Sent" if phase == "Sent" else "Error"
    queue.update_db(status=status, error="" if phase == "Sent" else phase)
    frappe.db.set_value(COMM, queue.communication, {"saures_phase": phase, "delivery_status": status})
    if phase == "Sent":
        for recipient in queue.recipients:
            recipient.db_set("status", "Sent", notify=False)


def cancel_queued(name):
    for id in frappe.get_all(QUEUE, filters={"email_account": name, "status": ["in", ["Not Sent", "Sending"]]}, pluck="name"):
        queue = frappe.get_doc(QUEUE, id, for_update=True)
        if queue.status in ("Not Sent", "Sending") and queue.communication and frappe.db.get_value(
                COMM, queue.communication, "saures_phase") in ("Queued", "Sending"):
            finish(queue, "Unknown" if queue.status == "Sending" else "Error")


def transmit(queue, box):
    # One SMTP transaction for all recipients. Never send a partial envelope.
    phase = "Error"
    try:
        # The queue may predate scanning. Check the actual MIME payload at dispatch.
        message = queue.message.encode("ascii")
        parsed = BytesParser(policy=SMTP).parsebytes(message)
        for part in parsed.walk():
            if part.is_multipart():
                continue
            if part.get_content_type() != "text/plain" or part.get_filename() or part.get_content_disposition():
                antivirus.scan(part.get_payload(decode=True))
        with mail_transport.smtp(box) as client:
            code, _ = client.mail(queue.sender)
            if code != 250:
                raise SMTPResponseException(code, b"")
            for recipient in queue.recipients:
                code, _ = client.rcpt(recipient.recipient)
                if code not in (250, 251):
                    raise SMTPResponseException(code, b"")
            phase = "Unknown"
            code, _ = client.data(message)
            if code == 250:
                return "Sent"
            if code >= 400:
                phase = "Error"
    except antivirus.Blocked:
        mail_accounts.log_error(box, "SMTP", "attachment")
        return "Error"
    except SMTPResponseException:
        phase = "Error"
    except Exception as exc:
        mail_accounts.log_error(box, "SMTP", "unknown" if phase == "Unknown" else exc)
        return phase
    mail_accounts.log_error(box, "SMTP", "rejected" if phase == "Error" else "unknown")
    return phase


def process_queue():
    mail_accounts._admin()
    # Keep the recovery scan and SMTP claims exclusive across commits.
    lock = _lock_name(QUEUE)
    if frappe.db.sql("SELECT GET_LOCK(%s, 0)", (lock,))[0][0] != 1:
        return 0
    try:
        return _process_queue()
    finally:
        frappe.db.sql("SELECT RELEASE_LOCK(%s)", (lock,))


def _process_queue():
    for id in frappe.get_all(COMM, filters={"saures_phase": "Sending"}, pluck="name", limit=BATCH):
        name = frappe.db.get_value(QUEUE, {"communication": id}, "name")
        if name:
            queue = frappe.get_doc(QUEUE, name, for_update=True)
            if queue.status == "Sending":
                finish(queue, "Unknown")
            frappe.db.commit()
    # The native claim commits before network I/O. An interrupted claim is
    # terminal, even if the process died before it recorded the SMTP reply.
    pending = frappe.get_all(COMM, filters={"saures_phase": "Queued"}, pluck="name",
                             order_by="creation", limit=BATCH)
    for id in pending:
        name = frappe.db.get_value(QUEUE, {"communication": id}, "name")
        if not name:
            continue
        queue = frappe.get_doc(QUEUE, name)
        if not queue.claim():
            frappe.db.rollback()
            continue
        frappe.db.set_value(COMM, id, {"saures_phase": "Sending", "delivery_status": "Sending"})
        frappe.db.commit()
        box = mail_accounts.account(queue.email_account, active=False, lock=True)
        queue = frappe.get_doc(QUEUE, name, for_update=True)
        if queue.status != "Sending":
            frappe.db.rollback()
            continue
        try:
            mail_accounts.account(box.name)
            doc = get_mail(id, lock=True)
            if doc.owner not in ("Administrator", box.saures_responsible):
                raise frappe.PermissionError
            target(doc.saures_ref_type, doc.saures_ref_name, True, user=doc.owner)
            if doc.sender != box.email_id or doc.message_id.strip("<>") != queue.message_id:
                raise frappe.PermissionError
            phase = transmit(queue, box)
        except (frappe.PermissionError, frappe.ValidationError):
            phase = "Error"
            mail_accounts.log_error(box, "send", "disabled")
        finish(queue, phase)
        frappe.db.commit()
    return len(pending)


@post
def sync(account):
    from .mail_receive import receive

    mail_accounts._admin()
    box = mail_accounts.account(account, lock=True)
    if not box.saures_sync or not box.saures_history:
        raise frappe.PermissionError
    frappe.db.savepoint("mail_batch")
    try:
        return receive(box)
    except antivirus.Blocked as exc:
        frappe.db.rollback(save_point="mail_batch")
        mail_accounts.log_error(box, "sync", "attachment")
        return dict(count=0, error=str(exc))
    except Exception as exc:
        frappe.db.rollback(save_point="mail_batch")
        mail_accounts.log_error(box, "sync", exc)
        return dict(count=0, error=mail_transport.error_message(exc))


def background_tick():
    """One bounded pass. Keep native scheduler and mail delivery muted on the local site."""
    mail_accounts._admin()
    if (frappe.conf.get("mute_emails") or frappe.conf.get("disable_scheduler")
            or frappe.conf.get("pause_scheduler")):
        return
    process_queue()
    # Resolve each mailbox inside its own transaction. A broken account or
    # diagnostic history must not prevent the next mailbox from syncing.
    names = frappe.get_all(mail_accounts.ACCOUNT, filters={
        "saures_responsible": ("is", "set"), "saures_enabled": 1, "saures_sync": 1,
    }, pluck="name", order_by="creation")
    for name in names:
        try:
            sync(name)
            frappe.db.commit()
        except Exception:
            frappe.db.rollback()
            frappe.logger("saures_mail").warning("Scheduled mailbox sync failed")
