"""Read-only IMAP batches. A mailbox row lock covers cursor and message inserts."""
import hashlib
import re
from datetime import timezone
from email import policy
from email.errors import MessageError
from email.parser import BytesParser
from email.utils import getaddresses, parsedate_to_datetime

import frappe
from bs4 import BeautifulSoup
from frappe.utils import getdate, now_datetime

from . import mail, mail_accounts, mail_transport
from .counterparty.api import CP, internal_write
from .counterparty.archive import archived

MAX_RAW = 10 * 1024 * 1024
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
MESSAGE_ID = r"<[A-Za-z0-9.!#$%&'*+/=?^_\x60{|}~-]+@[A-Za-z0-9.-]+>"


class RejectedMessage(Exception):
    """Permanent content rejection before any database or file writes."""


def response(result):
    status, lines = result
    if status != "OK" or not lines or lines[0] is None:
        raise mail_transport.MailError("Ошибка IMAP")
    return lines


def fetch(client, uid):
    size = response(client.uid("FETCH", str(uid), "(RFC822.SIZE)"))[0]
    match = re.search(rb"RFC822.SIZE (\d+)", size)
    if not match:
        raise mail_transport.MailError("Ошибка IMAP")
    if int(match[1]) > MAX_RAW:
        raise RejectedMessage
    data = response(client.uid("FETCH", str(uid), "(BODY.PEEK[])"))[0]
    if not isinstance(data, tuple) or len(data[1]) != int(match[1]):
        raise mail_transport.MailError("Неполное письмо")
    return data[1]


def plain(msg):
    part = msg.get_body(preferencelist=("plain", "html"))
    if not part:
        return ""
    try:
        value = part.get_content(errors="replace")
    except LookupError:
        value = part.get_payload(decode=True).decode("utf-8", errors="replace")
    if part.get_content_type() == "text/html":
        soup = BeautifulSoup(value, "html.parser")
        for tag in soup.select("script, style, iframe, object, embed, svg, template"):
            tag.decompose()
        value = soup.get_text("\n", strip=True)
    return value


def match_sender(sender):
    candidates = set(frappe.get_all(CP, filters={"email": sender}, pluck="name", limit=2))
    for contact in frappe.get_all("Contact Email", filters={"email_id": sender}, pluck="parent", limit=3):
        cp = frappe.db.get_value("Contact", contact, mail.LINK)
        if cp:
            candidates.add(cp)
    if len(candidates) == 1:
        name = candidates.pop()
        if not archived(CP, name):
            return name


def thread(doc, msg):
    refs = re.findall(MESSAGE_ID, str(msg.get("References", ""))[:4000])[-10:]
    direct = re.findall(MESSAGE_ID, str(msg.get("In-Reply-To", ""))[:1000])
    doc.saures_references = " ".join(mid.strip("<>") for mid in refs)
    for mid in reversed(refs + direct):
        matches = frappe.get_all(mail.COMM, filters={"email_account": doc.email_account,
                                  "message_id": mid, "saures_phase": ["in", ["Received", "Sent"]]},
                                  pluck="name", limit=2)
        if len(matches) != 1:
            continue
        parent = frappe.get_doc(mail.COMM, matches[0])
        if doc.sender not in [parent.sender.lower(), *parent.to_list(), *parent.cc_list()]:
            continue
        doc.in_reply_to = parent.name
        doc.saures_thread = parent.saures_thread
        if parent.saures_ref_name and not archived(parent.saures_ref_type, parent.saures_ref_name):
            mail.set_target(doc, parent.saures_ref_type, parent.saures_ref_name, False)
            return
        break
    cp = match_sender(doc.sender)
    if cp:
        mail.set_target(doc, CP, cp, False)


def store(box, validity, uid, raw):
    digest = hashlib.sha256(raw).hexdigest()
    if frappe.db.exists(mail.COMM, {"email_account": box.name, "saures_digest": digest}):
        return 0
    key = hashlib.sha256(f"{box.name}\0INBOX\0{validity}\0{uid}".encode()).hexdigest()
    doc = mail.new_mail(box, key, "Received")
    try:
        msg, attachments = prepare_message(doc, raw)
    except (frappe.ValidationError, ValueError, LookupError, MessageError,
            RecursionError, OverflowError) as exc:
        raise RejectedMessage from exc
    doc.saures_digest = digest
    doc.saures_thread = key
    doc.saures_validity = validity
    doc.imap_folder = "INBOX"
    doc.uid = uid
    doc.owner = box.saures_responsible
    doc.user = box.saures_responsible
    thread(doc, msg)
    doc.flags.in_receive = True
    with internal_write("saures_mail_write"):
        doc.insert(ignore_permissions=True)
        for filename, payload in attachments:
            mail.save_attachment(doc, filename, payload)
    return 1


def prepare_message(doc, raw):
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    sender = getaddresses(msg.get_all("From", []))
    if len(sender) != 1 or not sender[0][1]:
        raise frappe.ValidationError("Не указан отправитель")
    doc.sender = mail.addresses(sender[0][1]).lower()
    doc.recipients = mail.addresses(", ".join(e for _, e in getaddresses(msg.get_all("To", [])) if e))
    doc.cc = mail.addresses(", ".join(e for _, e in getaddresses(msg.get_all("Cc", [])) if e))
    msgid = str(msg.get("Message-ID", "")).strip()
    doc.message_id = msgid if len(msgid) <= 250 and re.fullmatch(MESSAGE_ID, msgid) else None
    if msg.get("Date"):
        date = parsedate_to_datetime(str(msg["Date"]))
        doc.communication_date = (date.astimezone(timezone.utc).replace(tzinfo=None)
                                  if date.tzinfo else date)
    mail.content(doc, str(msg.get("Subject", ""))[:140], plain(msg))
    attachments = []
    size = 0
    for part in msg.iter_attachments():
        filename = part.get_filename()
        if filename:
            payload = part.get_payload(decode=True)
            mail.validate_attachment(filename, payload, size)
            size += len(payload)
            attachments.append((filename, payload))
    return msg, attachments


def receive(box):
    count = skipped = 0
    with mail_transport.imap(box) as client:
        response(client.select("INBOX", readonly=True))
        validity = client.response("UIDVALIDITY")[1][0]
        if not validity:
            raise mail_transport.MailError("Отсутствует UIDVALIDITY")
        validity = validity.decode("ascii")
        if not validity.isdigit() or not 0 < int(validity) <= 4294967295:
            raise mail_transport.MailError("Неверный UIDVALIDITY")
        cursor = int(box.saures_uid or 0)
        if box.saures_validity and box.saures_validity != validity:
            if box.saures_history == "new":
                box.db_set({"saures_sync": 0, "saures_history": None,
                            "saures_uid": 0, "saures_validity": None})
                mail_accounts.log_error(box, "sync", "uidvalidity")
                return dict(count=0, error="Выберите период заново")
            cursor = 0
        args = ["UID", f"{cursor + 1}:*"]
        if box.saures_since:
            since = getdate(box.saures_since)
            args.extend(["SINCE", f"{since.day:02}-{MONTHS[since.month - 1]}-{since.year}"])
        hits = response(client.uid("SEARCH", None, *args))[0]
        for uid in sorted({int(value) for value in hits.split() if int(value) > cursor})[:mail.BATCH]:
            if uid > 4294967295:
                raise mail_transport.MailError("Неверный UID")
            try:
                count += store(box, validity, uid, fetch(client, uid))
            except RejectedMessage:
                skipped += 1
                mail_accounts.log_error(box, "receive", "rejected", uid=uid, validity=validity)
            cursor = uid
        box.db_set({"saures_uid": cursor, "saures_validity": validity, "saures_last_sync": now_datetime()})
    return dict(count=count, skipped=skipped)
