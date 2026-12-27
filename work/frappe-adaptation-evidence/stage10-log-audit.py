"""Synthetic integration checks on a new isolated site. Never print records or input values."""
import base64
import collections
import html
import json
import logging
import os
from pathlib import Path
import re
import secrets
from time import time
from unittest.mock import patch
from urllib.parse import quote
from uuid import uuid4

import frappe
import frappe.handler
from werkzeug.wrappers import Request
from saures_crm import bots, mail, mail_accounts, mail_transport, messenger, speech, telephony


SITE = "saures-test.localhost"
MARK = "synthetic" + secrets.token_hex(10)
TOKEN = str(secrets.randbelow(10**11) + 10**11) + ":" + secrets.token_hex(24)
MAX_TOKEN = secrets.token_hex(25)
PEER = secrets.randbelow(10**10) + 10**10
MAIL = MARK + "@example.invalid"
BODY = MARK + " confidential"
FILE = MARK + ".txt"
PAYLOAD = base64.b64encode(BODY.encode()).decode()
SAMPLES = {"marker": MARK, "telegram": TOKEN, "max": MAX_TOKEN, "email": MAIL,
           "body": BODY, "file": FILE, "content": PAYLOAD, "peer": str(PEER)}
SENT = []
MODE = "normal"


def connect():
    frappe.init(SITE, sites_path="sites")
    frappe.connect()
    assert frappe.conf.saures_local_owner == os.environ["SAURES_OWNER"]
    assert frappe.conf.saures_catalog_test_mode and frappe.conf.mute_emails
    assert frappe.conf.disable_scheduler and frappe.conf.pause_scheduler
    assert not any(frappe.conf.get(k) for k in ("saures_messenger_network", "saures_telephony_network",
                                                "enable_frappe_logger", "monitor", "developer_mode"))
    assert mail_transport.offline_site(SITE, frappe.conf) and not telephony.network()
    assert not frappe.db.get_single_value("System Settings", "enable_scheduler")
    frappe.set_user("Administrator")


def rpc(method, **args):
    path = "/api/method/saures_crm." + method
    cmd = "saures_crm." + method
    frappe.local.request = Request.from_values(path=path, method="POST", json=args)
    frappe.local.form_dict = frappe._dict(cmd=cmd, **args)
    try:
        result = frappe.handler.execute_cmd(cmd)
        assert not (set(frappe.form_dict) & set(args))
        assert not any(v in str(frappe.form_dict) for v in SAMPLES.values())
        return result
    except Exception:
        from frappe.utils.error import get_error_metadata
        assert not any(v in get_error_metadata() for v in SAMPLES.values())
        if method == "messenger.send":
            log = frappe.log_error(title="Integration test failure")
            assert not any(v in str(log.as_dict()) for v in SAMPLES.values())
        raise
    finally:
        frappe.local.request = None
        frappe.local.form_dict = frappe._dict()


def exchange(channel, token, method, params):
    assert token == (TOKEN if channel == "Telegram" else MAX_TOKEN)
    if method == "getMe":
        return dict(ok=True, result=dict(id=int(TOKEN.split(":")[0]), is_bot=True, first_name="Synthetic"))
    if method == "/me":
        return dict(user_id=PEER + 1, is_bot=True, first_name="Synthetic")
    if method == "getUpdates":
        contact = dict(id=PEER, first_name=MARK, is_bot=False)
        item = dict(date=int(time()) - 100, message_id=1, text=BODY,
                    chat=dict(id=PEER, type="private", first_name=MARK), **{"from": contact})
        if MODE == "edit":
            item.update(text=BODY + " edited", edit_date=int(time()))
            return dict(ok=True, result=[dict(update_id=2, edited_message=item)])
        return dict(ok=True, result=[dict(update_id=1, message=item)])
    if method == "/updates":
        raise RuntimeError(MARK + MAX_TOKEN)
    assert method in ("sendMessage", "sendDocument")
    assert params["chat_id"] == PEER
    SENT.append(method)
    if MODE == "timeout":
        raise TimeoutError(TOKEN + BODY)
    result = dict(message_id=len(SENT) + 10, date=int(time()),
                  chat=dict(id=PEER, type="private", first_name=MARK), text=BODY)
    if method == "sendDocument":
        result.update(document=dict(file_id=MARK, file_unique_id=MARK, file_size=len(BODY.encode()),
                                    file_name=FILE, mime_type="text/plain"))
    return dict(ok=True, result=result)


def messenger_test():
    global MODE
    with patch.object(bots, "exchange", exchange):
        for channel, token in (("Telegram", TOKEN), ("MAX", MAX_TOKEN)):
            name = rpc("messenger.save", channel=channel, title=MARK, employee="Administrator", token=token)
            assert rpc("messenger.check", name=name)["verified"]
            rpc("messenger.toggle", name=name, enabled=1)
            if channel == "Telegram":
                telegram = name
            else:
                assert rpc("messenger.sync", name=name)["error"]
        rpc("messenger.sync", name=telegram)
        dialog = rpc("messenger.dialogs")[0]
        scope = dialog.send_scope
        assert re.fullmatch("[a-f0-9]{64}", scope)
        name = dialog.name
        MODE = "edit"
        rpc("messenger.sync", name=telegram)
        assert rpc("messenger.thread", name=name)[0].body == BODY + " edited"
        frappe.db.commit()
        key = str(uuid4())
        assert rpc("messenger.send_status", name=name, operation=key) == {"status": "not_found"}
        args = dict(name=name, body=BODY, operation=key, filename=FILE, content=PAYLOAD)
        result = rpc("messenger.send", **args)
        assert result["status"] == "Принято провайдером"
        frappe.db.commit()
        frappe.destroy()
        connect()
        assert rpc("messenger.send_status", name=name, operation=key) == result
        assert rpc("messenger.dialogs")[0].send_scope == scope
        assert rpc("messenger.send", **args) == result and SENT == ["sendDocument"]
        assert frappe.db.count(messenger.MESSAGE, {"operation": key}) == 1
        MODE = "timeout"
        key = str(uuid4())
        assert rpc("messenger.send", name=name, body=BODY, operation=key)["status"] == messenger.UNKNOWN
        assert rpc("messenger.send_status", name=name, operation=key)["status"] == messenger.UNKNOWN
        assert SENT == ["sendDocument", "sendMessage"]
        assert rpc("messenger.reconcile", name=rpc("messenger.send_status", name=name, operation=key)["name"],
                   decision="found")["status"] == messenger.REVIEWED["found"]
        assert rpc("messenger.send_status", name=name, operation=key)["status"] == messenger.REVIEWED["found"]
        assert SENT == ["sendDocument", "sendMessage"]
        frappe.db.commit()
        print("PASS Telegram reload, attachment, status, unknown, MAX failure", flush=True)


def other_channels():
    password = secrets.token_urlsafe(27)
    SAMPLES["password"] = password
    box = rpc("mail_accounts.save", title=MARK, email=MAIL, sender=MARK, login=MAIL,
              imap_host="imap.example.invalid", smtp_host="smtp.example.invalid",
              imap_port=993, smtp_port=465, responsible="Administrator", password=password)["name"]
    assert MARK not in box
    rpc("mail_accounts.save", name=box, title=MARK, email=MAIL, sender=MARK, login=MAIL,
        imap_host="imap.example.invalid", smtp_host="smtp.example.invalid",
        imap_port=993, smtp_port=465, responsible="Administrator", signature=BODY)
    assert rpc("mail_accounts.check", name=box)["errors"]
    mail_accounts.log_error(frappe.get_doc("Email Account", box), "SMTP", mail_transport.MailError(password))
    mail_accounts.log_error(frappe.get_doc("Email Account", box), "SMTP", RuntimeError(password + MAIL))
    mail_accounts.log_error(frappe.get_doc("Email Account", box), "IMAP", TimeoutError(password))
    west, key = secrets.token_hex(24), secrets.token_hex(24)
    SAMPLES.update(west=west, speech=key)
    rpc("telephony.save", data={"host": "pbx.example.invalid", "west_confirmed": 1},
        token=west, speech_key=key)
    assert rpc("telephony.check", provider="west")["error"]
    with patch.object(telephony, "https", side_effect=telephony.ProviderError(west + key + MAIL)):
        assert rpc("telephony.check", provider="west")["error"]
    with patch.object(telephony, "https", side_effect=RuntimeError(key + BODY)):
        try:
            speech._submit({"Authorization": "Api-Key " + key}, speech._payload(BODY.encode()))
        except RuntimeError:
            pass
    with patch.object(messenger, "_dialog", side_effect=RuntimeError(TOKEN + BODY + FILE)):
        try:
            rpc("messenger.send", name="synthetic", body=BODY, operation=str(uuid4()), content=PAYLOAD)
        except frappe.ValidationError as exc:
            assert MARK not in str(exc) and TOKEN not in str(exc)
        else:
            raise AssertionError("Expected a safe failure")
    assert frappe.db.count("Version", {"ref_doctype": "Email Account", "docname": box})
    assert frappe.db.count("Error Log", {"method": "Integration test failure"})
    # Exercise Frappe's child-row data layout without changing any business document.
    from saures_crm.integration_log import redact_version
    doc = frappe._dict(ref_doctype="CRM Call Log", docname="WC-synthetic",
                       data=json.dumps(dict(changed=[["saures_transcript", BODY, FILE]],
                       added=[["links", dict(value=MAIL)]], removed=[["links", dict(value=MARK)]],
                       row_changed=[["links", MAIL, 1, [["value", TOKEN, PAYLOAD]]]])))
    redact_version(doc)
    assert not any(value in doc.data for value in SAMPLES.values())
    assert len(json.loads(doc.data)["row_changed"][0]) == 4
    frappe.db.commit()
    print("PASS mail, WestCall, SpeechKit and unexpected failure", flush=True)


def scan():
    needles = {}
    for kind, value in SAMPLES.items():
        for representation in (value, html.escape(value), quote(value, safe=""),
                               base64.b64encode(value.encode()).decode()):
            needles[representation.encode()] = kind
    hits = collections.defaultdict(set)

    def check(source, value):
        raw = value if isinstance(value, bytes) else str(value).encode()
        for marker, kind in needles.items():
            if marker in raw:
                hits[source].add(kind)

    tables = frappe.db.sql("SELECT table_name FROM information_schema.tables "
                           "WHERE table_schema=DATABASE() AND table_name LIKE 'tab%'")
    logs = sorted(name for name, in tables if re.search(
        r"Log$|History$|Audit|Error|^tabVersion$|^tabScheduled Job Type$|^tabSaures Qualification Request$",
        name) and name not in ("tabCRM Call Log", "tabSaures Messenger Dialog"))
    for name in logs:
        assert re.fullmatch(r"[a-zA-Z0-9 _-]+", name)
        for row in frappe.db.sql("SELECT * FROM `" + name + "`"):
            check(name, row)
    for dt, fields in (("Email Account", ["saures_errors", "saures_imap_result", "saures_smtp_result"]),
                       ("Email Queue", ["error"]), (messenger.ACCOUNT, ["error"]),
                       (telephony.CALL, ["saures_audio_error"]), (speech.OP, ["error"])):
        for row in frappe.get_all(dt, fields=fields):
            check(dt, row)
    check(telephony.SETTINGS, telephony.settings().error)
    paths = [Path("logs"), Path("sites") / SITE / "logs", Path("sites") / SITE / "error-snapshots"]
    files = [p for root in paths for p in root.rglob("*") if p.is_file() and not p.is_symlink()]
    for path in files:
        check(path.name, path.read_bytes())
    print("Tables", ", ".join(logs), flush=True)
    print("Scanned", len(logs), "log tables,", len(files), "files, 6 integration error surfaces",
          "hits", {k: sorted(v) for k, v in hits.items()}, flush=True)
    assert not hits
    versions = frappe.get_all("Version", filters={"ref_doctype": messenger.MESSAGE}, pluck="data")
    assert any("body" in row for row in versions)
    print("PASS Version field names retained, no synthetic markers", flush=True)


if __name__ == "__main__":
    connect()
    try:
        if os.environ.get("SAURES_SITE") not in (None, SITE):
            raise RuntimeError("Not a test site")
        assert "saures_crm.integration_log.redact_version" in frappe.get_hooks("doc_events")["Version"]["before_insert"]
        with patch.object(mail_transport, "public_endpoint", side_effect=AssertionError("network")) as dns:
            if not frappe.db.count(messenger.ACCOUNT):
                messenger_test()
            else:
                print("Existing synthetic accounts, checking additional log sources", flush=True)
            other_channels()
            dns.assert_not_called()
        logging.shutdown()
        scan()
    finally:
        frappe.destroy()
