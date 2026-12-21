"""Bounded, opt-in sandbox transport primitives; no connections or CRM writes.

A future runner must supply authenticated TLS sessions, confirmed sandbox scope,
and durable cursor/SMTP claim storage. Importing this module does not use network.
Provider and CRM mapping qualification is intentionally separate.
"""

import hashlib
import json
import re
import ssl
from dataclasses import dataclass, field
from datetime import datetime
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import format_datetime


UID_MAX = 2**32 - 1
MAX_FETCH_RANGE = 50
MAX_RAW = 65536
MAX_BODY = 20000
MAX_SUBJECT = 250
_ID = re.compile(r'[A-Za-z0-9._:-]{1,128}\Z')
_LOCAL = re.compile(r'[A-Za-z0-9!#$%&\x27*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&\x27*+/=?^_`{|}~-]+)*\Z')
_LABEL = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\Z')


class Rejected(ValueError):
    """Only a stable reason is exposed; no message data/provider error."""


def identifier(value):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise Rejected('INVALID_IDENTIFIER')
    return value


def number(value, lower=1, upper=UID_MAX):
    if type(value) is not int or not lower <= value <= upper:
        raise Rejected('INVALID_UID')
    return value


def address(value):
    if not isinstance(value, str) or len(value) > 254 or value.count('@') != 1:
        raise Rejected('INVALID_ADDRESS')
    local, domain = value.split('@')
    parts = domain.split('.')
    if len(local) > 64 or not _LOCAL.fullmatch(local) or len(parts) < 2 or any(not _LABEL.fullmatch(p) for p in parts):
        raise Rejected('INVALID_ADDRESS')
    return local + '@' + domain.lower()


def string(value, maximum, single=False):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise Rejected('INVALID_TEXT')
    if any((ord(char) < 32 and char not in '\n\r\t') or 127 <= ord(char) < 160 or 0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise Rejected('INVALID_TEXT')
    if single and ('\r' in value or '\n' in value):
        raise Rejected('INVALID_TEXT')
    if not single and '\r' in value.replace('\r\n', ''):
        raise Rejected('INVALID_TEXT')
    return value.replace('\r\n', '\n').strip()


def _digest(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=True, separators=(',', ':')).encode('ascii')).hexdigest()


@dataclass(frozen=True)
class Cursor:
    mailbox: str
    uidvalidity: int
    last_uid: int


@dataclass(frozen=True)
class FetchPlan:
    status: str
    mailbox: str
    uidvalidity: int
    start: int | None = None
    end: int | None = None


def plan_fetch(cursor, mailbox, uidvalidity, uidnext, limit=MAX_FETCH_RANGE):
    """No I/O. A changed epoch never silently resets the cursor."""
    identifier(mailbox)
    number(uidvalidity)
    number(uidnext)
    number(limit, 1, MAX_FETCH_RANGE)
    if not isinstance(cursor, Cursor) or cursor.mailbox != mailbox:
        raise Rejected('CURSOR_SCOPE_REQUIRED')
    number(cursor.uidvalidity)
    number(cursor.last_uid, 0)
    if cursor.uidvalidity != uidvalidity or cursor.last_uid >= uidnext:
        return FetchPlan('RESET_REQUIRED', mailbox, uidvalidity)
    if cursor.last_uid + 1 == uidnext:
        return FetchPlan('EMPTY', mailbox, uidvalidity)
    start = cursor.last_uid + 1
    return FetchPlan('FETCH', mailbox, uidvalidity, start, min(start + limit - 1, uidnext - 1))


def external_key(mailbox, uidvalidity, uid):
    """Stable within one trusted, configured account+folder mailbox identity."""
    return _digest('imap-uid-v1', identifier(mailbox), number(uidvalidity), number(uid))


@dataclass(frozen=True)
class Inbound:
    external_key: str
    uid: int
    sender: str = field(repr=False)
    recipient: str = field(repr=False)
    subject: str = field(repr=False)
    body: str = field(repr=False)
    raw_sha256: str


def _one_address(message, header):
    values = message.get_all(header, [])
    if len(values) != 1 or values[0].defects or len(values[0].addresses) != 1 or any(g.display_name is not None for g in values[0].groups):
        raise Rejected('AMBIGUOUS_ADDRESS')
    return address(values[0].addresses[0].addr_spec)


def normalize_plain(raw, mailbox, uidvalidity, uid, approved_recipient):
    """Only small, single-part text/plain; no attachments, HTML or addresses guessed."""
    key = external_key(mailbox, uidvalidity, uid)
    expected = address(approved_recipient)
    if type(raw) is not bytes or not 1 <= len(raw) <= MAX_RAW:
        raise Rejected('RAW_LIMIT')
    try:
        message = BytesParser(policy=policy.default).parsebytes(raw)
        if message.defects or any(getattr(h, 'defects', ()) for h in message.values()):
            raise Rejected('INVALID_MIME')
        if message.is_multipart() or message.get_content_type() != 'text/plain' or message.get_content_disposition() is not None or message.get_filename() is not None:
            raise Rejected('UNSUPPORTED_MIME')
        for header in ('Content-Type', 'Content-Transfer-Encoding', 'MIME-Version', 'Subject', 'Reply-To'):
            if len(message.get_all(header, [])) > 1:
                raise Rejected('DUPLICATE_HEADER')
        if any(message.get_all(h, []) for h in ('Cc', 'Bcc', 'Resent-From', 'Resent-To')):
            raise Rejected('AMBIGUOUS_ADDRESS')
        sender, recipient = _one_address(message, 'From'), _one_address(message, 'To')
        if recipient != expected or (message.get_all('Reply-To', []) and _one_address(message, 'Reply-To') != sender):
            raise Rejected('ADDRESS_SCOPE')
        charset = (message.get_content_charset() or 'us-ascii').lower()
        if charset not in ('us-ascii', 'ascii', 'utf-8', 'cp1251', 'windows-1251', 'koi8-r'):
            raise Rejected('UNSUPPORTED_CHARSET')
        if str(message.get('Content-Transfer-Encoding', '7bit')).lower() not in ('7bit', '8bit', 'base64', 'quoted-printable'):
            raise Rejected('UNSUPPORTED_ENCODING')
        subject = string(str(message.get('Subject', '')), MAX_SUBJECT, single=True)
        body = string(message.get_content(errors='strict'), MAX_BODY)
        if message.defects:
            raise Rejected('INVALID_MIME')
        return Inbound(key, uid, sender, recipient, subject, body, hashlib.sha256(raw).hexdigest())
    except Rejected:
        raise
    except Exception:
        raise Rejected('INVALID_MIME') from None


def _require_tls(session, host, authorized):
    """No plain/fake socket fallback. Authentication and egress are caller-owned."""
    if authorized is not True or not isinstance(host, str) or len(host) > 253 or not all(_LABEL.fullmatch(p) for p in host.split('.')) or '.' not in host:
        raise Rejected('AUTHORIZATION_REQUIRED')
    try:
        sock = session.sock
        if (not isinstance(sock, ssl.SSLSocket) or not sock.context.check_hostname or sock.context.verify_mode != ssl.CERT_REQUIRED
                or getattr(sock.context, 'keylog_filename', None) or getattr(session, 'debug', 0) or getattr(session, 'debuglevel', 0)
                or sock.server_hostname.lower() != host.lower() or sock.version() not in ('TLSv1.2', 'TLSv1.3') or not sock.getpeercert()):
            raise Rejected('TLS_REQUIRED')
    except Exception:
        raise Rejected('TLS_REQUIRED') from None


def _metadata(session, name):
    response = session.response(name)
    if not isinstance(response, tuple) or len(response) != 2 or response[0] != name:
        raise Rejected('IMAP_METADATA')
    data = response[1]
    if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], bytes) or not re.fullmatch(rb'[0-9]{1,10}', data[0]):
        raise Rejected('IMAP_METADATA')
    return number(int(data[0]))


def _uids(result, plan):
    status, data = result
    if status != 'OK' or not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], bytes) or len(data[0]) > MAX_FETCH_RANGE * 11:
        raise Rejected('IMAP_SEARCH')
    values = data[0].split()
    if len(values) > MAX_FETCH_RANGE or any(not re.fullmatch(rb'[0-9]{1,10}', v) for v in values):
        raise Rejected('IMAP_SEARCH')
    ids = [number(int(v)) for v in values]
    if sorted(set(ids)) != ids or any(not plan.start <= i <= plan.end for i in ids):
        raise Rejected('IMAP_SEARCH')
    return ids


def _fetch_raw(session, uid):
    # One UID, peek only, a capped partial body; reject partial/oversized results.
    status, data = session.uid('FETCH', str(uid), f'(UID RFC822.SIZE BODY.PEEK[]<0.{MAX_RAW + 1}>)')
    if status != 'OK' or not isinstance(data, list) or len(data) != 2 or data[1] != b')' or not isinstance(data[0], tuple) or len(data[0]) != 2:
        raise Rejected('IMAP_FETCH')
    metadata, raw = data[0]
    if type(metadata) is not bytes or type(raw) is not bytes or len(metadata) > 512 or len(raw) > MAX_RAW:
        raise Rejected('IMAP_FETCH')
    # Some servers return differing field order; accept only this deliberately
    # narrow shape, with the three fields exactly once, not arbitrary literals.
    match = re.fullmatch(rb'[0-9]{1,10} \((UID [0-9]{1,10} RFC822\.SIZE [0-9]{1,10}|RFC822\.SIZE [0-9]{1,10} UID [0-9]{1,10}) BODY\[\]<0> \{([0-9]{1,10})\}', metadata)
    if not match:
        raise Rejected('IMAP_FETCH')
    fields = dict(zip(match[1].split()[::2], match[1].split()[1::2]))
    if int(fields[b'UID']) != uid or not 1 <= len(raw) == int(fields[b'RFC822.SIZE']) == int(match[2]) <= MAX_RAW:
        raise Rejected('IMAP_FETCH')
    return raw


@dataclass(frozen=True)
class InboundBatch:
    status: str
    messages: tuple[Inbound, ...]
    proposed_cursor: Cursor | None


def pull_inbox(session, *, host, sandbox_authorized, mailbox, approved_recipient, cursor, limit=MAX_FETCH_RANGE):
    """Use a caller-supplied authenticated IMAP session. Never persist cursor.

    Commit proposed_cursor only once the entire batch has been durably handled.
    A rejected/unsupported/vanished message aborts this batch without advancement.
    """
    identifier(mailbox)
    address(approved_recipient)
    number(limit, 1, MAX_FETCH_RANGE)
    if not isinstance(cursor, Cursor) or cursor.mailbox != mailbox:
        raise Rejected('CURSOR_SCOPE_REQUIRED')
    _require_tls(session, host, sandbox_authorized)
    try:
        if session.select('INBOX', readonly=True)[0] != 'OK':
            raise Rejected('IMAP_EXAMINE')
        plan = plan_fetch(cursor, mailbox, _metadata(session, 'UIDVALIDITY'), _metadata(session, 'UIDNEXT'), limit)
        if plan.status != 'FETCH':
            return InboundBatch(plan.status, (), None)
        ids = _uids(session.uid('SEARCH', None, 'UID', f'{plan.start}:{plan.end}'), plan)
        messages = tuple(normalize_plain(_fetch_raw(session, uid), mailbox, plan.uidvalidity, uid, approved_recipient) for uid in ids)
        return InboundBatch('FETCHED', messages, Cursor(mailbox, plan.uidvalidity, plan.end))
    except Rejected:
        raise
    except Exception:
        raise Rejected('IMAP_FAILED') from None
    finally:
        try:
            session.logout()  # Never CLOSE (potential EXPUNGE).
        except Exception:
            try:
                session.shutdown()
            except Exception:
                pass


@dataclass(frozen=True)
class Outbound:
    request_id: str
    message_id: str
    sender: str = field(repr=False)
    recipient: str = field(repr=False)
    wire: bytes = field(repr=False)
    sha256: str


def build_smtp(*, request_id, sender, recipient, approved_sender, approved_recipient, subject, body, created_at):
    """Build deterministic wire bytes for one immutable, explicitly scoped intent."""
    ident = identifier(request_id)
    sender, recipient = address(sender), address(recipient)
    if sender != address(approved_sender) or recipient != address(approved_recipient):
        raise Rejected('ADDRESS_SCOPE')
    subject = string(subject, MAX_SUBJECT, single=True)
    body = string(body, MAX_BODY)
    if not isinstance(created_at, datetime) or created_at.tzinfo is None or created_at.utcoffset() is None:
        raise Rejected('INVALID_DATE')
    msgid = f'<{_digest("smtp-intent-v1", ident, sender)}@{sender.split("@", 1)[1]}>'
    message = EmailMessage(policy=policy.SMTP)
    message['From'], message['To'] = sender, recipient
    message['Subject'], message['Date'], message['Message-ID'] = subject, format_datetime(created_at), msgid
    message.set_content(body, charset='utf-8', cte='quoted-printable')
    wire = message.as_bytes()
    # QP expansion is bounded separately; no SMTPUTF8 required for envelope.
    if len(wire) > MAX_RAW * 4 or not wire.isascii():
        raise Rejected('WIRE_LIMIT')
    return Outbound(ident, msgid, sender, recipient, wire, hashlib.sha256(wire).hexdigest())


@dataclass(frozen=True)
class Submission:
    status: str
    stage: str


def _reply(result):
    if not isinstance(result, tuple) or len(result) != 2 or type(result[0]) is not int or not 100 <= result[0] <= 599:
        raise Rejected('SMTP_REPLY')
    return result[0]


def submit_smtp(session, *, host, sandbox_authorized, approved_sender, approved_recipient, outbound, claim_once):
    """Attempt once on an authenticated TLS session, never retry DATA.

    claim_once(request_id, sha256) must durably and atomically claim the immutable
    intent before returning True (duplicates, changed hash and uncertainty False).
    A crash after claim but before recording outcome MUST be reconciled as UNKNOWN.
    SMTP_ACCEPTED means provider acknowledged submission, not final delivery.
    """
    if not isinstance(outbound, Outbound) or outbound.sender != address(approved_sender) or outbound.recipient != address(approved_recipient):
        raise Rejected('ADDRESS_SCOPE')
    identifier(outbound.request_id)
    if type(outbound.wire) is not bytes or not 1 <= len(outbound.wire) <= MAX_RAW * 4 or not outbound.wire.isascii() or hashlib.sha256(outbound.wire).hexdigest() != outbound.sha256:
        raise Rejected('WIRE_INTEGRITY')
    # Guard against a handcrafted Outbound, including extra/changed envelope headers.
    try:
        mime = BytesParser(policy=policy.default).parsebytes(outbound.wire)
        if (mime.defects or any(getattr(h, 'defects', ()) for h in mime.values()) or mime.is_multipart() or mime.get_content_type() != 'text/plain'
                or mime.get_filename() is not None or mime.get_content_charset() != 'utf-8' or str(mime['Content-Transfer-Encoding']) != 'quoted-printable'
                or set(h.lower() for h in mime.keys()) != {'from', 'to', 'subject', 'date', 'message-id', 'content-type', 'content-transfer-encoding', 'mime-version'}
                or len(mime.keys()) != len(set(h.lower() for h in mime.keys())) or _one_address(mime, 'From') != outbound.sender or _one_address(mime, 'To') != outbound.recipient
                or str(mime['Message-ID']) != f'<{_digest("smtp-intent-v1", outbound.request_id, outbound.sender)}@{outbound.sender.split("@", 1)[1]}>'
                or str(mime['Message-ID']) != outbound.message_id):
            raise Rejected('WIRE_INTEGRITY')
        string(str(mime['Subject']), MAX_SUBJECT, single=True)
        string(mime.get_content(errors='strict'), MAX_BODY)
        if mime.defects:
            raise Rejected('WIRE_INTEGRITY')
    except Exception:
        raise Rejected('WIRE_INTEGRITY') from None
    _require_tls(session, host, sandbox_authorized)
    stage = 'claim'
    try:
        if not callable(claim_once) or claim_once(outbound.request_id, outbound.sha256) is not True:
            return Submission('BLOCKED_CLAIM', stage)
        stage = 'mail'
        if _reply(session.mail(outbound.sender)) != 250:
            return Submission('NOT_SUBMITTED', stage)
        stage = 'rcpt'
        if _reply(session.rcpt(outbound.recipient)) not in (250, 251, 252):
            return Submission('NOT_SUBMITTED', stage)
        stage = 'data'
        code = _reply(session.data(outbound.wire))
        if code == 250:
            return Submission('SMTP_ACCEPTED', stage)
        if 400 <= code <= 599:
            return Submission('SMTP_REJECTED', stage)
        return Submission('UNKNOWN', stage)
    except Exception:
        return Submission('UNKNOWN' if stage == 'data' else ('BLOCKED_CLAIM' if stage == 'claim' else 'NOT_SUBMITTED'), stage)
    finally:
        # A session belongs to exactly one attempt; close rather than accidentally
        # reusing a partially accepted transaction. Do not mask the outcome.
        try:
            session.close()
        except Exception:
            pass
