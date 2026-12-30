"""Run only in a fresh owned synthetic Frappe backend with no external network."""
from base64 import b64encode
from contextlib import contextmanager, nullcontext
from email.message import EmailMessage
import os
from pathlib import Path
from secrets import token_hex
import socket
import tempfile
from threading import Thread
from time import time
from unittest.mock import patch
from uuid import uuid4

import frappe
from saures_crm import antivirus, bots, mail, mail_accounts, mail_receive, mail_transport, messenger as m
from saures_crm.counterparty import api


SITE = "saures-test.localhost"
THREAT = b"synthetic threat marker"
CLEAN = b"synthetic clean file"
TOKENS = ["10001:" + token_hex(24) for _ in range(2)] + ["10002:" + token_hex(24)]
MAX_TOKEN = token_hex(24)
calls = []


def exchange(channel, token, method, params):
    calls.append((token, method))
    if channel == "Telegram":
        assert token in TOKENS
        if method == "getMe":
            answer = dict(id=int(token.split(":")[0]), is_bot=True, first_name="Synthetic")
        elif method == "getUpdates":
            contact = dict(id=12345, first_name="Synthetic", is_bot=False)
            item = dict(date=int(time()), message_id=1, text="Synthetic",
                        chat=dict(id=12345, type="private", first_name="Synthetic"), **{"from": contact})
            answer = [dict(update_id=1, message=item)]
        else:
            raise AssertionError("Unexpected provider operation")
        return dict(ok=True, result=answer)
    assert token == MAX_TOKEN
    if method == "/me":
        return dict(user_id=10101, is_bot=True, first_name="Synthetic")
    assert method == "/updates"
    message = dict(recipient=dict(chat_type="dialog", chat_id=12345),
                   sender=dict(user_id=12345, first_name="Synthetic", is_bot=False),
                   timestamp=int(time()) * 1000, body=dict(mid="mid.1", seq=1, text="Synthetic MAX"))
    return dict(marker=1, updates=[dict(update_type="message_created", message=message)])


def connect():
    frappe.init(SITE, sites_path="sites")
    frappe.connect()
    assert frappe.conf.saures_local_owner == os.environ["SAURES_OWNER"]
    assert frappe.conf.saures_catalog_test_mode and frappe.conf.mute_emails
    assert frappe.conf.disable_scheduler and frappe.conf.pause_scheduler
    assert not any(frappe.conf.get(k) for k in ("saures_telephony_network", "saures_messenger_network"))
    assert mail_transport.offline_site(SITE, frappe.conf)
    assert not frappe.db.get_single_value("System Settings", "enable_scheduler")
    frappe.set_user("Administrator")


def bot_tests():
    name = m.save("Synthetic", "Telegram", "Administrator", TOKENS[0])
    assert m.check(name)["verified"]
    m.toggle(name, 1)
    assert not m.sync(name)["error"]
    dialog = m.dialogs()[0].name
    original = m.thread(dialog)
    assert len(original) == 1
    frappe.db.commit()
    for index in (2, 1):
        m.save("Synthetic", "Telegram", "Administrator", TOKENS[index], name=name)
        account = m._account(name)
        assert not account.verified and not account.enabled and account.get_password("token") == TOKENS[index]
        assert not any(token in str(m.accounts()) for token in TOKENS)
        try:
            m.toggle(name, 1)
        except frappe.ValidationError:
            pass
        else:
            raise AssertionError("Enabled before check")
        result = m.check(name)
        assert calls[-1] == (TOKENS[index], "getMe")
        assert bool(result["verified"]) == (index == 1)
        assert not result["enabled"] and str(result["external_id"]) == "10001"
        frappe.db.commit()
    m.toggle(name, 1)
    assert not m.sync(name)["error"]
    assert calls[-1] == (TOKENS[1], "getUpdates")
    assert m.thread(dialog) == original
    assert frappe.db.count(m.MESSAGE, {"dialog": dialog}) == 1
    frappe.db.commit()
    frappe.destroy()
    connect()
    assert m._account(name).get_password("token") == TOKENS[1]
    print("PASS Telegram token rotation, wrong bot denied, same bot verified, history retained", flush=True)
    max_name = m.save("Synthetic MAX", "MAX", "Administrator", MAX_TOKEN)
    assert m.check(max_name)["verified"]
    m.toggle(max_name, 1)
    assert not m.sync(max_name)["error"]
    max_dialog = next(d.name for d in m.dialogs() if d.account == max_name)
    cp = api.create_counterparty(dict(display_name="Synthetic MAX", kind="Физлицо", legal_name="",
                                      inn="", kpp="", ogrn="", city="", phone="", email=""),
                                 request_id=str(uuid4()), confirm_duplicates=1)["name"]
    assert not m.history(api.CP, cp)
    m.bind(max_dialog, cp)
    history = m.history(api.CP, cp)
    assert len(history) == 1 and history[0].channel == "MAX" and history[0].dialog == max_dialog
    assert api.get_counterparty(cp)["counterparty"]["name"] == cp
    with patch.object(frappe, "has_permission", return_value=False):
        assert max_dialog not in [d.name for d in m.dialogs()]
    assert m.thread(max_dialog)[0].name == history[0].name
    frappe.db.commit()
    print("PASS MAX access restriction and binding, counterparty card, same history item", flush=True)
    return dialog, max_dialog


@contextmanager
def scanner():
    with tempfile.TemporaryDirectory() as folder, socket.socket(socket.AF_UNIX) as server:
        path = str(Path(folder) / "clamd.sock")
        server.bind(path)
        server.listen()
        server.settimeout(0.2)
        seen = []
        running = True

        def listen():
            while running:
                try:
                    client, _ = server.accept()
                except TimeoutError:
                    continue
                with client, client.makefile("rb") as stream:
                    assert stream.read(10) == b"zINSTREAM\0"
                    size = int.from_bytes(stream.read(4), "big")
                    data = stream.read(size)
                    assert len(data) == size and stream.read(4) == bytes(4)
                    seen.append(data)
                    client.sendall(b"stream: Synthetic FOUND\0" if data == THREAT else b"stream: OK\0")

        thread = Thread(target=listen)
        thread.start()
        try:
            with patch.object(antivirus, "SOCKET", path):
                yield seen
        finally:
            running = False
            thread.join(3)


def attachments(dialogs):
    before = frappe.db.count("File")
    for dialog in dialogs:
        try:
            m.send(dialog, "Synthetic", str(uuid4()), filename="test.txt", content=b64encode(THREAT).decode())
        except antivirus.Threat:
            pass
        else:
            raise AssertionError("Attachment not blocked")
    assert not any(method in ("sendDocument", "/messages") for _, method in calls)
    assert frappe.db.count("File") == before
    name = mail_accounts.save(title="Synthetic", email="box@example.invalid", sender="Synthetic",
                              login="box@example.invalid", responsible="Administrator",
                              imap_host="imap.example.invalid", smtp_host="smtp.example.invalid",
                              imap_port=993, smtp_port=465, password=token_hex(24))["name"]
    box = mail_accounts.account(name, active=False)
    message = EmailMessage()
    message["From"] = "sender@example.invalid"
    message["To"] = box.email_id
    message["Subject"] = "Synthetic"
    message.set_content("Synthetic")
    message.add_attachment(CLEAN, maintype="application", subtype="octet-stream", filename="clean.txt")
    clean = message.as_bytes()
    message.add_attachment(THREAT, maintype="application", subtype="octet-stream", filename="blocked.txt")
    class Inbox:
        def select(self, folder, readonly):
            assert folder == "INBOX" and readonly
            return "OK", [b"2"]

        def response(self, key):
            assert key == "UIDVALIDITY"
            return "OK", [b"41"]

        def uid(self, op, *args):
            if op == "SEARCH":
                return "OK", [b"1 2"]
            raw = message.as_bytes() if args[0] == "1" else clean
            if args[1] == "(RFC822.SIZE)":
                return "OK", [b"RFC822.SIZE " + str(len(raw)).encode()]
            return "OK", [(b"BODY", raw)]

    with patch.object(mail_transport, "imap", return_value=nullcontext(Inbox())):
        assert mail_receive.receive(box) == {"count": 1, "blocked": 1}
    assert str(box.saures_uid) == "2" and frappe.db.count(mail.COMM, {"email_account": name}) == 1
    doc = frappe.get_doc(mail.COMM, frappe.db.get_value(mail.COMM, {"email_account": name}, "name"))
    assert mail.attachment(doc, mail.files(doc)[0].name)[1] == CLEAN
    assert frappe.db.count("File") == before + 1
    with patch.object(antivirus, "SOCKET", "/nonexistent/clamd.sock"):
        try:
            mail.attachment(doc, mail.files(doc)[0].name)
        except antivirus.Blocked:
            pass
        else:
            raise AssertionError("Unscanned download")
    print("PASS blocked Telegram, MAX and multi-file IMAP, approved file stored and checked again", flush=True)


if __name__ == "__main__":
    connect()
    try:
        assert not frappe.db.count(m.ACCOUNT) and not frappe.db.count("Email Account")
        with patch.object(bots, "exchange", exchange), patch.object(
                mail_transport, "public_endpoint", side_effect=AssertionError("DNS forbidden")) as dns:
            dialogs = bot_tests()
            with scanner() as seen:
                attachments(dialogs)
            assert seen.count(THREAT) == 3 and seen.count(CLEAN) == 3
            dns.assert_not_called()
        frappe.db.commit()
        print("PASS 3 threats, 3 clean decisions, no external calls", flush=True)
    finally:
        frappe.destroy()
