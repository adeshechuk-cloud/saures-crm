"""Independent MAIL checks. Run from the isolated bench with env/bin/python -.
To verify persisted state after restart or restore, pass verify RUN_TAG.
To resume after early failure before first sync, pass resume RUN_TAG.
To check stored outbound state and send new test replies, pass outgoing RUN_TAG.
To check non-owner access and credential clearing, pass security RUN_TAG.
The local TLS peers only run inside this process. No external mail or DNS.
"""
import base64
import contextlib
from datetime import datetime, timedelta, timezone
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import format_datetime
import json
import os
from pathlib import Path
import re
import secrets
import socketserver
import ssl
import subprocess
import sys
import tempfile
import threading
import traceback
from unittest.mock import patch
from uuid import uuid4

SITE = "saures-test.localhost"
HOST = "smtp.example.invalid"
CP = "Saures Counterparty"
TAG = sys.argv[2] if sys.argv[1:2] in (["verify"], ["resume"], ["outgoing"], ["security"]) else "qa" + uuid4().hex[:10]
DOMAIN = "@example.invalid"
SECRET = secrets.token_urlsafe(24)
PAYLOAD = b"SAURES QA\x00\xff"
B64 = base64.b64encode(PAYLOAD).decode()
NOW = datetime.now(timezone.utc)
messages = {}
delivered = []
commands = []
validity = 41
smtp_mode = "ok"
failed_uid = None
lock = threading.Event()
resume = threading.Event()


def message(key, sender, html=False, reply=False, old=False):
    msg = EmailMessage(policy=policy.SMTP)
    msg["From"] = f"Тест <{sender}>"
    msg["To"] = TAG + DOMAIN
    msg["Cc"] = "copy" + DOMAIN
    msg["Date"] = format_datetime(NOW - timedelta(days=60 if old else 1))
    msg["Subject"] = "Проверка " + TAG
    msg["Message-ID"] = f"<{key}.{TAG}{DOMAIN}>"
    if reply:
        msg["In-Reply-To"] = msg["References"] = f"<first.{TAG}{DOMAIN}>"
    if html:
        msg.set_content('<p>Кириллица</p><img src="https://example.invalid/pixel">'
                        '<a href="javascript:alert(1)">Ссылка</a><script>alert(2)</script>', subtype="html")
    else:
        msg.set_content("Привет, мир", charset="windows-1251")
    if key == "first":
        msg.add_attachment(PAYLOAD, maintype="application", subtype="octet-stream", filename="данные.bin")
    return msg.as_bytes()


class Peer(socketserver.StreamRequestHandler):
    """Minimal SMTP+IMAP wire fixtures. Retain command names, never authentication data."""

    def handle(self):
        self.request.settimeout(8)
        try:
            if self.server.starttls:
                with self.request.makefile("rwb", buffering=0) as channel:
                    self.channel = channel
                    self.upgrade()
            with tls.wrap_socket(self.request, server_side=True) as stream, stream.makefile("rwb", buffering=0) as channel:
                self.channel = channel
                if self.server.smtp:
                    self.smtp()
                else:
                    self.imap()
        except (OSError, EOFError):
            pass

    def upgrade(self):
        if self.server.smtp:
            self.write(b"220 synthetic SMTP")
            assert self.read().startswith(b"ehlo ")
            self.write(b"250-synthetic")
            self.write(b"250 STARTTLS")
            assert self.read().upper() == b"STARTTLS"
            self.write(b"220 TLS")
        else:
            self.write(b"* OK synthetic IMAP")
            tag, command = self.read().split()
            assert command == b"CAPABILITY"
            self.write(b"* CAPABILITY IMAP4rev1 STARTTLS")
            self.write(tag + b" OK capability")
            tag, command = self.read().split()
            assert command == b"STARTTLS"
            self.write(tag + b" OK TLS")
        commands.append(b"STARTTLS")

    def write(self, line):
        self.channel.write(line + b"\r\n")

    def read(self):
        line = self.channel.readline()
        if not line:
            raise EOFError
        return line.rstrip(b"\r\n")

    def smtp(self):
        if not self.server.starttls:
            self.write(b"220 synthetic SMTP")
        authenticated = False
        recipients = []
        while True:
            line = self.read()
            cmd = line.split()[0].upper()
            commands.append(cmd)
            if cmd == b"EHLO":
                self.write(b"250-synthetic")
                self.write(b"250 AUTH PLAIN")
            elif cmd == b"AUTH":
                authenticated = base64.b64decode(line.split()[-1]).endswith(b"\0" + SECRET.encode())
                self.write(b"235 authenticated" if authenticated else b"535 rejected")
            elif cmd == b"QUIT":
                self.write(b"221 bye")
                return
            elif not authenticated:
                self.write(b"530 authenticate")
            elif cmd == b"RCPT":
                recipients.append(line.split(b"<")[1].split(b">")[0].decode())
                self.write(b"250 accepted")
            elif cmd == b"DATA":
                self.write(b"354 send")
                data = []
                while (line := self.read()) != b".":
                    data.append(line[1:] if line.startswith(b"..") else line)
                if smtp_mode == "error":
                    self.write(b"550 rejected")
                    continue
                delivered.append((recipients, BytesParser(policy=policy.default).parsebytes(b"\r\n".join(data))))
                recipients = []
                if smtp_mode == "unknown":
                    return
                self.write(b"250 accepted")
            else:
                self.write(b"250 OK")

    def imap(self):
        if not self.server.starttls:
            self.write(b"* OK synthetic IMAP")
        authenticated = False
        while True:
            tag, cmd, *args = self.read().split()
            cmd = cmd.upper()
            commands.append(cmd)
            status = b"OK"
            next_uid = max(messages, default=0) + 1
            if cmd == b"CAPABILITY":
                self.write(b"* CAPABILITY IMAP4rev1")
            elif cmd == b"LOGIN":
                authenticated = args[-1].strip(b'"') == SECRET.encode()
                if not authenticated:
                    status = b"NO"
            elif cmd == b"LOGOUT":
                self.write(b"* BYE")
                self.write(tag + b" OK logout")
                return
            elif not authenticated:
                status = b"NO"
            elif cmd == b"EXAMINE":
                self.write(b"* %d EXISTS" % len(messages))
                self.write(b"* OK [UIDVALIDITY %d]" % validity)
                self.write(b"* OK [UIDNEXT %d]" % next_uid)
                status = b"OK [READ-ONLY]"
            elif cmd == b"STATUS":
                self.write(b"* STATUS INBOX (UIDNEXT %d UIDVALIDITY %d)" % (next_uid, validity))
            elif cmd == b"UID" and args[0].upper() == b"SEARCH":
                query = b" ".join(args).upper()
                commands.append(query)
                start = re.search(rb"UID (\d+):", query)
                since = re.search(rb"SINCE ([\w-]+)", query)
                cutoff = datetime.strptime(since[1].decode().title(), "%d-%b-%Y").date() if since else None
                uids = [str(uid).encode() for uid in sorted(messages)
                        if uid >= (int(start[1]) if start else 1)
                        and (not cutoff or (NOW - timedelta(days=60 if uid == 1 else 1)).date() >= cutoff)]
                self.write(b"* SEARCH " + b" ".join(uids))
            elif cmd == b"UID" and args[0].upper() == b"FETCH":
                uid = int(args[1])
                raw = messages[uid]
                if uid == failed_uid:
                    return
                if lock.is_set():
                    resume.wait(6)
                if args[2] == b"(RFC822.SIZE)":
                    self.write(b"* %d FETCH (UID %d RFC822.SIZE %d)" % (uid, uid, len(raw)))
                elif args[2] == b"(BODY.PEEK[])":
                    self.write(b"* %d FETCH (UID %d BODY[] {%d}" % (uid, uid, len(raw)))
                    self.write(raw + b")")
                else:
                    status = b"BAD"
            elif cmd not in (b"NOOP", b"CLOSE", b"UNSELECT"):
                status = b"BAD"
            self.write(tag + b" " + status + b" done")


@contextlib.contextmanager
def peers():
    global tls
    with tempfile.TemporaryDirectory() as path, contextlib.ExitStack() as stack:
        cert, key = path + "/cert", path + "/key"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=" + HOST, "-addext", "subjectAltName=DNS:" + HOST,
                        "-out", cert, "-keyout", key], check=True, capture_output=True)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(cert, key)
        ports = {}
        for port in (465, 993, 143, 587):
            server = stack.enter_context(socketserver.ThreadingTCPServer(("127.0.0.1", 0), Peer))
            server.smtp = port in (465, 587)
            server.starttls = port in (143, 587)
            ports[port] = server.server_address
            threading.Thread(target=server.serve_forever, daemon=True).start()
            stack.callback(server.shutdown)

        def endpoint(host, port):
            assert host == HOST
            return ports[int(port)]

        factory = ssl.create_default_context

        def trust(*a, **kw):
            ctx = factory(*a, **kw)
            ctx.load_verify_locations(cert)
            return ctx

        stack.enter_context(patch.object(transport, "endpoint", endpoint))
        yield patch.object(transport.ssl, "create_default_context", trust)



def run(ids, fn):
    label = ",".join(f"MAIL-{n:02}" for n in ids)
    try:
        fn()
        frappe.db.commit()
    except Exception as exc:
        frappe.db.rollback()
        frames = traceback.extract_tb(exc.__traceback__)
        summary = " ".join(f"{Path(f.filename).name}:{f.lineno}" for f in frames[-4:])
        print(label, "FAIL", type(exc).__name__, summary, flush=True)
        return False
    print(label, "PASS", flush=True)
    return True


def denied(fn, *args, **kwargs):
    frappe.db.savepoint("qa_denied")
    try:
        fn(*args, **kwargs)
    except (frappe.PermissionError, frappe.ValidationError, ValueError, transport.MailError):
        frappe.db.rollback(save_point="qa_denied")
        return
    raise AssertionError("unexpected permission")


def create_account(suffix=""):
    email = TAG + suffix + DOMAIN
    return accounts.save(title=TAG + suffix, email=email, sender="Тест",
                         imap_host=HOST, smtp_host=HOST, imap_port=993, smtp_port=465,
                         login=email, responsible="Administrator", password=SECRET)


def account(name):
    return next(row for row in accounts.list_accounts() if row["name"] == name)


def setup():
    global main, second
    main = create_account()["name"]
    second = create_account("b")["name"]
    assert main != second and not commands
    assert account(main)["email"] == TAG + DOMAIN and account(main)["has_password"]
    row = account(second)
    values = {key: row[key] for key in ("name", "email", "sender", "imap_host", "smtp_host",
                                        "imap_port", "smtp_port", "login", "responsible")}
    values.update(imap_port=143, smtp_port=587)
    accounts.save(**values, title=TAG + " edited", signature="Подпись")
    assert account(second)["title"] == TAG + " edited" and account(second)["has_password"]
    assert frappe.get_doc("Email Account", second).get_password() == SECRET
    assert frappe.db.count("Email Account", {"name": ["in", [main, second]]}) == 2
    assert account(main)["status"] == "unchecked"
    denied(accounts.toggle, main, 1, sync=1, history="7")


def blocked():
    denied(transport.endpoint, HOST, 993)
    for ip in ("127.0.0.1", "10.1.1.1", "169.254.169.254", "192.168.1.1", "172.16.0.1",
               "::1", "fc00::1", "::ffff:127.0.0.1"):
        with patch.object(transport.socket, "getaddrinfo", return_value=[(2, 1, 6, "", (ip, 993))]):
            denied(transport.public_endpoint, HOST, 993)
    for host in ("localhost", "http://example.invalid", "127.0.0.1", "internal.local"):
        denied(transport.validate_host, host, 993, "IMAP")
    denied(transport.validate_host, HOST, 80, "SMTP")


def tls_failure():
    for name in (main, second):
        result = accounts.check(name)
        assert result["status"] == "error"
        assert result["smtp_result"] == result["imap_result"] == "Недействительный сертификат"
    assert not {b"LOGIN", b"AUTH"}.intersection(commands)
    commands.clear()


def check():
    for name in (main, second):
        result = accounts.check(name)
        assert result["imap_result"] == result["smtp_result"] == "OK"
        assert result["status"] == "connected" and result["checked_at"]
        assert SECRET not in json.dumps(result, default=str)
        denied(accounts.toggle, name, 1, sync=1, history="all")
        accounts.toggle(name, 1, sync=1, history="7")
    assert b"LOGIN" in commands and b"AUTH" in commands and commands.count(b"STARTTLS") == 2
    assert not delivered


def cp(email, suffix):
    data = dict(display_name=TAG + suffix, kind="Физлицо", legal_name="", inn="", kpp="",
                ogrn="", city="", phone="", email=email)
    return api.create_counterparty(data, request_id=str(uuid4()), confirm_duplicates=1)["name"]


def prepare():
    global person
    if sys.argv[1:2] == ["resume"]:
        person = frappe.db.get_value(CP, {"email": "known" + TAG + DOMAIN}, "name")
        assert person and frappe.db.count(CP, {"email": "shared" + TAG + DOMAIN}) == 2
    else:
        person = cp("known" + TAG + DOMAIN, "A")
        for suffix in ("B", "C"):
            cp("shared" + TAG + DOMAIN, suffix)
    messages.update({
        1: message("old", "known" + TAG + DOMAIN, old=True),
        2: message("first", "Known" + TAG + DOMAIN),
        3: message("reply", "known" + TAG + DOMAIN, reply=True),
        4: message("html", "unknown" + TAG + DOMAIN, html=True),
        5: message("shared", "shared" + TAG + DOMAIN),
    })
    messages[6] = messages[2]


def inbox(name=None):
    return mail.list_mail(account=name or main, folder="Received")


def read_rows():
    global first, reply, html, ambiguous
    rows = inbox()
    assert len(rows) == 4
    first = next(r for r in rows if r["files"])
    reply = next(r for r in rows if "reply." in r["message_id"])
    html = next(r for r in rows if "html." in r["message_id"])
    ambiguous = next(r for r in rows if "shared." in r["message_id"])
    assert first["account"] == main and first["status"] == "Received"
    assert frappe.db.exists("Communication", first["name"])


def incoming():
    result = mail.sync(main)
    assert result["count"] == 4
    read_rows()
    assert account(main)["last_sync"]
    assert any(b"SINCE" in command for command in commands)
    assert not {b"STORE", b"EXPUNGE", b"SELECT"}.intersection(commands)


def headers():
    assert first["subject"] == "Проверка " + TAG and "Привет, мир" in first["body"]
    assert "first." + TAG in first["message_id"] and first["date"]
    assert TAG + DOMAIN in first["recipients"] and "copy" + DOMAIN in first["cc"]
    assert ("known" + TAG + DOMAIN) in first["sender"].lower()
    assert not first["seen"]
    assert mail.read(first["name"])["seen"]
    assert first["name"] not in {r["name"] for r in mail.list_mail(account=main, folder="Unread")}


def file_check(row):
    file = row["files"][0]
    assert file["size"] == len(PAYLOAD)
    doc = frappe.get_doc("File", file["name"])
    assert doc.is_private and doc.attached_to_name == row["name"]
    assert doc.attached_to_doctype == "Communication"
    assert base64.b64decode(mail.download(row["name"], file["name"])["content"]) == PAYLOAD


def dedup():
    assert not mail.sync(main)["count"] and len(inbox()) == 4
    assert mail.sync(second)["count"] == 4 and len(inbox(second)) == 4
    assert {r["name"] for r in inbox()}.isdisjoint(r["name"] for r in inbox(second))
    denied(mail.download, first["name"], next(r for r in inbox(second) if r["files"])["files"][0]["name"])


def resume_sync():
    global failed_uid
    messages[7] = message("recover", "recover" + TAG + DOMAIN)
    failed_uid = 7
    try:
        result = mail.sync(main)
        assert result["count"] == 0 and result["error"]
    finally:
        failed_uid = None
    assert len(inbox()) == 4
    assert mail.sync(main)["count"] == 1 and len(inbox()) == 5
    assert not mail.sync(main)["count"]


def concurrency():
    messages[8] = message("race", "race" + TAG + DOMAIN)
    before = len(commands)
    results = []

    def sync():
        connect()
        try:
            results.append(mail.sync(main)["count"])
            frappe.db.commit()
        except Exception as exc:
            results.append(type(exc).__name__)
        finally:
            frappe.destroy()

    lock.set()
    worker = threading.Thread(target=sync)
    worker.start()
    try:
        for _ in range(50):
            if b"UID" in commands[before:]:
                break
            threading.Event().wait(0.05)
        assert b"UID" in commands[before:]
        other = threading.Thread(target=sync)
        other.start()
        other.join(0.2)
    finally:
        lock.clear()
        resume.set()
        worker.join(10)
    other.join(10)
    assert len(results) == 2 and results.count(1) == 1
    frappe.db.rollback()
    assert len(inbox()) == 6 and not mail.sync(main)["count"]


def uid_change():
    global validity
    validity += 1
    messages[2] = message("reused", "change" + TAG + DOMAIN)
    mail.sync(main)
    rows = inbox()
    assert len(rows) == 7 and any("reused." in r["message_id"] for r in rows)
    assert first["name"] in {r["name"] for r in rows}
    assert not mail.sync(main)["count"]


def malformed():
    messages[9] = b"Subject: broken\r\n\r\nMissing sender\r\n"
    result = mail.sync(main)
    assert result["count"] == 0 and result["error"] and len(inbox()) == 7
    assert account(main)["errors"]
    messages[9] = message("forged", "unknown" + TAG + DOMAIN, reply=True)
    assert mail.sync(main)["count"] == 1
    item = next(r for r in inbox() if "forged." in r["message_id"])
    assert not item["reference"] and not item["reply_to"] and item["thread"] != first["thread"]


def links():
    assert not html["reference"] and not ambiguous["reference"]
    assert first["thread"] == reply["thread"] and first["thread"] != html["thread"]
    assert reply["reply_to"] == first["name"]
    assert first["doctype"] == CP and first["reference"] == person


def records():
    global lead, deal
    mail.link(html["name"], CP, person)
    for dt in ("CRM Lead", "CRM Deal"):
        pipe = pipelines.default_pipeline(dt)
        args = dict(counterparty=person, pipeline=pipe, status=pipelines.first_stage(dt, pipe),
                    request_id=str(uuid4()))
        if dt == "CRM Lead":
            lead = api.create_lead(first_name=TAG, **args)["name"]
            row = mail.link(html["name"], dt, lead)
            assert row["doctype"] == dt and row["reference"] == lead
        else:
            deal = api.create_deal(**args)["name"]
            row = mail.link(ambiguous["name"], dt, deal)
            assert row["doctype"] == dt and row["reference"] == deal
        assert row["name"] in {item["name"] for item in mail.list_mail(doctype=dt, name=row["reference"])}
    assert frappe.db.get_value("CRM Lead", lead, api.LINK) == person
    assert frappe.db.get_value("CRM Deal", deal, api.LINK) == person
    assert {first["name"], html["name"], ambiguous["name"]} <= {
        r["name"] for r in mail.list_mail(doctype=CP, name=person)}
    assert len(frappe.parse_json(frappe.db.get_value("Communication", html["name"], "saures_links"))) >= 2


def protect():
    frappe.set_user("Guest")
    try:
        denied(mail.list_mail)
        denied(accounts.list_accounts)
        denied(mail.download, first["name"], first["files"][0]["name"])
    finally:
        frappe.set_user("Administrator")


def native_guard():
    box = frappe.get_doc("Email Account", main)
    denied(box.get_incoming_server)
    denied(box.get_smtp_server)
    box.enable_outgoing = 1
    denied(box.save)
    doc = frappe.get_doc("Communication", first["name"])
    doc.sender = "spoof" + DOMAIN
    denied(doc.save)
    doc = frappe.get_doc("File", first["files"][0]["name"])
    doc.is_private = 0
    denied(doc.save)
    file_check(first)


def secret_check():
    assert SECRET not in json.dumps(accounts.list_accounts(), default=str)
    assert SECRET not in json.dumps(mail.list_mail(), default=str)
    rows = frappe.db.sql("""SELECT password,encrypted FROM __Auth
                           WHERE doctype='Email Account' AND name=%s AND fieldname='password'""", main)
    assert len(rows) == 1 and rows[0][1] == 1 and SECRET not in rows[0][0]


def staff_check():
    from frappe.client import get

    name = "staff" + TAG + "@example.test"
    if not frappe.db.exists("User", name):
        frappe.get_doc(dict(doctype="User", email=name, first_name=TAG, user_type="System User",
                            send_welcome_email=0, roles=[dict(role="Sales User")])).insert()
    frappe.db.commit()
    frappe.set_user(name)
    try:
        denied(accounts.check, main)
        denied(accounts.toggle, main, 0)
        assert not accounts.list_accounts()
        denied(mail.download, first["name"], first["files"][0]["name"])
        denied(mail.send, first["name"])
        denied(get, "Email Account", main)
        denied(get, "Communication", first["name"])
        denied(get, "File", first["files"][0]["name"])
        assert not frappe.get_list("Communication", filters={"name": first["name"]})
    finally:
        frappe.set_user("Administrator")


def html_check():
    body = html["body"].lower()
    assert "кириллица" in body and not any(t in body for t in ("<script", "<img", "javascript:", "pixel"))


def native_secret():
    from frappe.client import get
    from frappe.utils.password import get_decrypted_password

    box = frappe.get_doc("Email Account", main)
    assert box.get_password() == SECRET
    assert SECRET not in json.dumps(get("Email Account", main), default=str)
    assert box.get_password not in frappe.whitelisted
    assert get_decrypted_password not in frappe.whitelisted
    assert SECRET not in json.dumps(box.as_dict(), default=str)



def make_draft(account=None, **options):
    args = dict(operation=str(uuid4()), account=account or main, recipients="to" + TAG + DOMAIN,
                cc="copy" + DOMAIN, bcc="blind" + DOMAIN, subject="Исходящее " + TAG,
                body="Тест " + TAG, doctype=CP, name=person)
    args.update(options)
    return mail.draft(**args)


def draft():
    global operation, draft_id
    operation = str(uuid4())
    row = make_draft(second, operation=operation)
    draft_id = row["name"]
    assert row["status"] == "Draft" and row["account"] == second
    assert not delivered
    assert frappe.db.exists("Communication", draft_id)
    assert make_draft(second, operation=operation)["name"] == draft_id
    assert mail.attach(draft_id, "данные.bin", B64)["files"]
    denied(make_draft, recipients="to" + DOMAIN + "\r\nBcc: unsafe" + DOMAIN)
    denied(make_draft, subject="unsafe\r\n")


def limit_check():
    data = base64.b64encode(b"0" * (5 * 1024 * 1024 + 1)).decode()
    denied(mail.attach, draft_id, "large.txt", data)
    denied(mail.attach, draft_id, "../bad.txt", B64)
    assert len(frappe.get_all("File", filters={"attached_to_name": draft_id})) == 1


def queue():
    assert mail.send(draft_id)["status"] == "Queued"
    assert not delivered
    assert mail.send(draft_id)["name"] == draft_id
    assert make_draft(second, operation=operation)["name"] == draft_id
    assert not delivered
    assert frappe.db.count("Email Queue", {"communication": draft_id}) == 1
    mail.process_queue()
    mail.process_queue()
    assert len(delivered) == 1

    check_sent()


def check_sent():
    before = len(delivered)
    row = next(r for r in mail.list_mail(account=second) if r["name"] == draft_id)
    assert row["status"] == "Sent" and row["message_id"]
    if delivered:
        destinations, result = delivered[0]
    else:
        doc = frappe.get_doc("Email Queue", {"communication": draft_id})
        destinations = [r.recipient for r in doc.recipients]
        result = BytesParser(policy=policy.default).parsebytes(doc.message.encode("ascii"))
    assert result["Subject"] == "Исходящее " + TAG
    assert TAG + "b" + DOMAIN in result["From"]
    assert set(destinations) == {"to" + TAG + DOMAIN, "copy" + DOMAIN, "blind" + DOMAIN}
    assert not result["Bcc"]
    assert "Подпись" in result.get_body().get_content()
    assert next(result.iter_attachments()).get_payload(decode=True) == PAYLOAD
    assert mail.send(draft_id)["name"] == draft_id
    mail.process_queue()
    assert len(delivered) == before


def interrupted():
    row = make_draft(subject="Interrupted " + TAG)
    mail.send(row["name"])
    before = len(delivered)
    transmit = mail.transmit

    def abort(*args):
        assert transmit(*args) == "Sent"
        raise InterruptedError

    with patch.object(mail, "transmit", abort):
        try:
            mail.process_queue()
        except InterruptedError:
            frappe.db.rollback()
    assert len(delivered) == before + 1
    assert frappe.db.get_value("Communication", row["name"], "saures_phase") == "Sending"
    frappe.destroy()
    connect()
    mail.process_queue()
    assert len(delivered) == before + 1
    assert frappe.db.get_value("Communication", row["name"], "saures_phase") == "Unknown"


def reply_mail(all_recipients=False):
    recipient = "known" + TAG + DOMAIN
    draft_row = make_draft(recipients=recipient, cc="copy" + DOMAIN if all_recipients else "",
                           bcc="", reply_to=first["name"], subject="Re: " + first["subject"])
    before = len(delivered)
    mail.send(draft_row["name"])
    mail.process_queue()
    delivery_check(draft_row, before)
    destinations, result = delivered[-1]
    assert recipient in destinations
    assert ("copy" + DOMAIN in destinations) == all_recipients
    assert first["message_id"].strip("<>") in result["In-Reply-To"]
    assert first["message_id"].strip("<>") in result["References"]
    assert draft_row["thread"] == first["thread"]


def forward():
    before = len(delivered)
    row = make_draft(subject="Fwd: " + first["subject"], body=first["body"])
    mail.attach(row["name"], "данные.bin", B64)
    mail.send(row["name"])
    mail.process_queue()
    delivery_check(row, before)
    recipients, sent = delivered[-1]
    assert "to" + TAG + DOMAIN in recipients and "Привет, мир" in sent.get_body().get_content()
    assert next(sent.iter_attachments()).get_payload(decode=True) == PAYLOAD
    assert not sent["In-Reply-To"]


def delivery_check(row, before):
    if len(delivered) != before + 1:
        status = frappe.db.get_value("Email Queue", {"communication": row["name"]}, "status")
        print("Delivery failed", status, "commands", commands[-10:])
        raise AssertionError


def failure(mode, expected):
    global smtp_mode
    smtp_mode = mode
    before = len(delivered)
    try:
        row = make_draft(subject=mode + " " + TAG)
        mail.send(row["name"])
        mail.process_queue()
        mail.process_queue()
        assert len(delivered) == before + (mode == "unknown")
        saved = next(r for r in mail.list_mail(account=main) if r["name"] == row["name"])
        assert saved["status"] == expected
        assert mail.send(row["name"])["status"] == expected
        assert frappe.db.count("Email Queue", {"communication": row["name"]}) == 1
    finally:
        smtp_mode = "ok"


def disable():
    pending = make_draft()
    mail.send(pending["name"])
    before = len(commands)
    accounts.toggle(main, 0)
    frappe.db.commit()
    disabled = account(main)
    assert not disabled["enabled"] and disabled["status"] == "disabled"
    denied(mail.sync, main)
    denied(make_draft)
    denied(mail.send, pending["name"])
    mail.process_queue()
    assert len(commands) == before
    assert frappe.db.get_value("Communication", pending["name"], "saures_phase") == "Error"
    assert len(inbox()) == 8
    file_check(first)


def enable():
    accounts.toggle(main, 1, sync=1, history="7")
    assert account(main)["enabled"]
    assert mail.sync(main)["count"] == 0
    assert len(inbox()) == 8
    before = len(delivered)
    mail.process_queue()
    assert len(delivered) == before


def log_check():
    for dt, fields in (("Error Log", ["error", "method"]), ("Activity Log", ["subject", "content"])):
        fields = [f for f in fields if frappe.get_meta(dt).has_field(f)]
        if fields:
            assert SECRET not in json.dumps(frappe.get_all(dt, fields=fields, limit=200), default=str)
    for path in [*Path("logs").glob("*.log"), *Path("sites", SITE, "logs").glob("*.log")]:
        assert SECRET.encode() not in path.read_bytes()


def load_accounts():
    global main, second
    main = next(r["name"] for r in accounts.list_accounts() if r["email"] == TAG + DOMAIN)
    second = next(r["name"] for r in accounts.list_accounts() if r["email"] == TAG + "b" + DOMAIN)


def resume_accounts():
    global SECRET
    load_accounts()
    SECRET = frappe.get_doc("Email Account", main).get_password()
    assert SECRET and frappe.get_doc("Email Account", second).get_password() == SECRET
    assert all(account(name)["enabled"] and account(name)["sync"]
               for name in (main, second))
    if sys.argv[1:2] == ["resume"]:
        assert not inbox(main) and not inbox(second)


def outgoing():
    global first, person, draft_id
    resume_accounts()
    first = next(r for r in inbox() if "first." + TAG in r["message_id"])
    person = first.get("counterparty") or first["reference"]
    draft_id = next(r["name"] for r in mail.list_mail(account=second)
                    if r["subject"] == "Исходящее " + TAG and r["status"] == "Sent")
    run([46, 52], staff_check)
    with peers() as trust, trust:
        run([23, 24, 28, 29, 30, 34], check_sent)
        run([25], reply_mail)
        run([26], lambda: reply_mail(True))
        run([27], forward)


def manager_access():
    from frappe.client import get

    name = "manager" + TAG + "@example.test"
    if not frappe.db.exists("User", name):
        frappe.get_doc(dict(doctype="User", email=name, first_name=TAG, user_type="System User",
                            send_welcome_email=0, roles=[dict(role="System Manager")])).insert()
    frappe.db.commit()
    sent = next(r for r in mail.list_mail(account=second) if r["status"] == "Sent")
    queue = frappe.db.get_value("Email Queue", {"communication": sent["name"]}, "name")
    assert queue
    objects = {"Email Account": main, "Communication": sent["name"],
               "File": sent["files"][0]["name"], "Email Queue": queue}
    frappe.set_user(name)
    try:
        assert "System Manager" in frappe.get_roles()
        denied(accounts.check, main)
        denied(accounts.toggle, main, 0)
        assert not accounts.list_accounts() and not mail.list_mail()
        for dt, docname in objects.items():
            denied(get, dt, docname)
            try:
                assert not frappe.get_list(dt, filters={"name": docname}, pluck="name")
            except frappe.PermissionError:
                frappe.db.rollback()
        method = frappe.override_whitelisted_method("frappe.client.get_password")
        assert method == "saures_crm.mail.block_native"
        denied(frappe.get_attr(method), doctype="Email Account", name=main, fieldname="password")
        denied(mail.download, sent["name"], sent["files"][0]["name"])
        denied(frappe.get_doc("File", sent["files"][0]["name"]).validate_private_file_access)
    finally:
        frappe.set_user("Administrator")


def clear_credential():
    before = account(main)
    rows = mail.list_mail(account=main)
    assert rows and before["has_password"]
    assert not frappe.db.count("Email Queue", {"email_account": main, "status": ["in", ["Sending", "Not Sent"]]})
    fields = ("name", "email", "title", "sender", "imap_host", "smtp_host", "imap_port", "smtp_port",
              "login", "responsible", "signature")
    try:
        result = accounts.save(**{k: before[k] for k in fields}, clear_password=1)
        assert not result["has_password"] and not result["enabled"] and not result["sync"]
        assert not frappe.db.sql("""SELECT 1 FROM __Auth WHERE doctype='Email Account'
                                  AND name=%s AND fieldname='password'""", main)
        assert not frappe.get_doc("Email Account", main).get_password(raise_exception=False)
        assert mail.list_mail(account=main) == rows
        file_check(next(r for r in rows if r["files"]))
        denied(accounts.check, main)
    finally:
        # Exercise the actual deletion in a transaction, retaining the fixture for later checks.
        frappe.db.rollback()
    assert frappe.get_doc("Email Account", main).get_password() == SECRET
    assert account(main)["enabled"] == before["enabled"]
    assert mail.list_mail(account=main) == rows


def verify():
    load_accounts()
    row = next(r for r in inbox() if "first." + TAG in r["message_id"])
    assert len(inbox()) == 8 and row["doctype"] in (CP, "CRM Lead")
    assert frappe.db.exists(row["doctype"], row["reference"])
    assert frappe.db.exists(CP, row.get("counterparty") or row["reference"])
    file_check(row)
    sent = next(r for r in mail.list_mail(account=second) if r["subject"] == "Исходящее " + TAG)
    assert sent["status"] == "Sent"
    file_check(sent)
    assert len({r["name"] for r in inbox()}) == len(inbox())
    assert frappe.get_doc("Email Account", main).get_password()
    assert frappe.db.count("Email Queue", {"communication": sent["name"], "status": "Sent"}) == 1


def connect():
    frappe.init(SITE, sites_path="sites")
    frappe.connect()
    assert frappe.conf.get("saures_catalog_test_mode") == 1
    assert frappe.conf.get("saures_local_owner") == os.environ["SAURES_OWNER"]
    assert frappe.conf.get("mute_emails") and frappe.conf.get("disable_scheduler")
    frappe.set_user("Administrator")


def main_test():
    if sys.argv[1:2] == ["security"]:
        resume_accounts()
        run([46, 47, 52], manager_access)
        run([47, 54, 60], clear_credential)
        return
    if sys.argv[1:2] == ["outgoing"]:
        outgoing()
        return
    if sys.argv[1:2] == ["verify"]:
        run([55, 60], verify)
        return
    resuming = sys.argv[1:2] == ["resume"]
    if resuming:
        if not run([], resume_accounts):
            return
    else:
        run([50, 59], blocked)
        if not run([3, 4, 5, 6], setup):
            return
        run([47], secret_check)
    if not run([], prepare):
        return
    with peers() as trust:
        if not resuming:
            run([49], tls_failure)
        with trust:
            if not resuming and not run([7, 8], check):
                return
            if not run([11, 12, 17], incoming):
                return
            run([13, 14], headers)
            run([15], lambda: file_check(first))
            run([16], dedup)
            run([18], resume_sync)
            run([19], concurrency)
            run([20], uid_change)
            run([44], malformed)
            run([35, 36, 37, 43, 44], links)
            run([38, 39], records)
            run([45], protect)
            run([46, 52], staff_check)
            run([47], native_secret)
            run([52, 59], native_guard)
            run([51], html_check)
            if run([21, 22], draft):
                run([53], limit_check)
                run([23, 24, 28, 29, 30, 34], queue)
            run([25], reply_mail)
            run([26], lambda: reply_mail(True))
            run([27], forward)
            run([31], lambda: failure("unknown", "Unknown"))
            run([32], lambda: failure("error", "Error"))
            run([33], interrupted)
            run([9, 54], disable)
            run([10], enable)
        print("TLS synthetic commands", {name.decode(): commands.count(name)
              for name in (b"STARTTLS", b"EXAMINE", b"UID", b"NOOP", b"AUTH", b"DATA", b"RCPT")})
        print("SMTP received", len(delivered), "IMAP stored", len(inbox()), len(inbox(second)))
    run([48], log_check)
    run([60], verify)


if __name__ == "__main__":
    import frappe
    from saures_crm import mail, mail_accounts as accounts, mail_transport as transport, pipelines
    from saures_crm.counterparty import api

    print("RUN_TAG", TAG, flush=True)
    connect()
    try:
        main_test()
    finally:
        frappe.destroy()
