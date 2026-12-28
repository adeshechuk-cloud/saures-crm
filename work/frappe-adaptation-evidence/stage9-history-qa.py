"""REC-04. Run with env/bin/python - on the disposable offline bench.

Keep the synthetic fixture for browser checks. Pass SAURES_QA_TAG from the
first run to repeat the checks without adding more records.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from io import BytesIO
import json
import os
from secrets import token_hex
from time import time
from unittest.mock import patch
from uuid import uuid4
import wave

import frappe
from frappe.utils import get_datetime
from saures_crm import bots, mail, mail_accounts, mail_receive, mail_transport, messenger
from saures_crm import messenger_files, pipelines, speech, telephony, timeline
from saures_crm.counterparty import api
from saures_crm.counterparty.install import synthetic_site


TAG = os.environ.get("SAURES_QA_TAG") or "rec" + token_hex(4)
ADDRESS = TAG + "@example.invalid"
OUTSIDER = TAG + "@example.test"
SALES = ("CRM Lead", "CRM Deal")
CHANNELS = ("Telegram", messenger.BUSINESS, "MAX")
HOST = "pbx.example.invalid"
TRANSCRIPT = "Подтверждаю встречу в четверг."
TEXT = "Согласование даты встречи".encode()


def wav():
    output = BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setparams((1, 2, 8000, 0, "NONE", ""))
        audio.writeframes(b"\x01\x00" * 8000)
    return output.getvalue()


def call(cards):
    config = frappe._dict(host=HOST)
    row = dict(UID=TAG, type="in", client="70000000001", via="70000000002", account="qa",
               start=datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0) - timedelta(minutes=3),
               duration="1", record="https://" + HOST + "/audio")
    telephony._apply(config, row, {"qa": "Administrator"}, {}, historical=True)
    name = telephony._key(HOST, TAG)
    for dt, target in cards.items():
        telephony.link(name, dt, target)
    doc = telephony.call_doc(name)
    with patch.object(telephony, "https", return_value=wav()):
        telephony._record(config, doc, row["record"])
    assert telephony.audio(name).get_data() == wav()
    result = dict(audioCursors={"finalIndex": "0"}, final=dict(alternatives=[dict(text=TRANSCRIPT)]))
    doc.saures_transcript = speech._parse_result(json.dumps({"result": result}).encode())[0]["text"]
    doc.saures_speech_status = "completed"
    telephony.save_call(doc)


def letters(cards):
    host = "mail.example.invalid"
    box = mail_accounts.save(title=TAG, email=ADDRESS, sender="Тест", imap_host=host, smtp_host=host,
                             imap_port=993, smtp_port=465, login=ADDRESS, responsible="Administrator",
                             password=token_hex(20))
    account = mail_accounts.account(box["name"], active=False)
    for uid, dt in enumerate(SALES, 1):
        letter = EmailMessage()
        letter["From"] = "partner@example.invalid"
        letter["To"] = ADDRESS
        letter["Subject"] = f"Встреча {uid} · {TAG}"
        letter.set_content("Предлагаю обсудить договор поставки.")
        letter.add_attachment(TEXT, maintype="text", subtype="plain", filename="meeting.txt")
        raw = letter.as_bytes()
        assert mail_receive.store(account, 1, uid, raw) == 1
        assert mail_receive.store(account, 1, uid, raw) == 0
        name = frappe.db.get_value(mail.COMM, {"email_account": account.name, "uid": uid}, "name")
        mail.link(name, dt, cards[dt])


def conversations(cards):
    for n, channel in enumerate(CHANNELS):
        business = TAG if channel == messenger.BUSINESS else ""
        name = messenger.save(TAG + str(n), channel, "Administrator", business_id=business)
        account = frappe.get_doc(messenger.ACCOUNT, name)
        stamp = int(time()) - 30 * (n + 1)
        body = f"Встреча в четверг · {channel}"
        if channel == "MAX":
            update = dict(update_type="message_created", message=dict(
                recipient=dict(chat_type="dialog", chat_id=901), timestamp=stamp * 1000,
                sender=dict(user_id=901, first_name="Алексей"), body=dict(mid="mid.1", text=body)))
        else:
            data = dict(message_id=1, date=stamp, text=body, business_connection_id=business,
                        chat=dict(id=901, first_name="Алексей", type="private"), **{"from": {"id": 901}})
            if not business:
                data["document"] = dict(file_id="local", file_name="plan.txt", file_size=len(TEXT))
            update = {"business_message" if business else "message": data}
        for _ in range(2):
            messenger._apply(account, bots.event(account.channel, update, business))
        assert frappe.db.count(messenger.MESSAGE, {"account": name}) == 1
        item = frappe.get_doc(messenger.MESSAGE, {"account": name})
        if channel == "Telegram":
            messenger_files.save(item, messenger_files.validate("plan.txt", TEXT))
            messenger._store(item)
            assert messenger_files.read(item) == TEXT
            # Use identical timestamps on both sides of the page boundary.
            for number in range(2, 54):
                data.update(message_id=number, date=stamp - 3600, text=f"Архив {number}")
                data.pop("document", None)
                messenger._apply(account, bots.event(account.channel, update))
        messenger.bind(item.dialog, cards[api.CP])
        for dt in SALES:
            messenger.link(item.name, dt, cards[dt])


def seed():
    frappe.get_doc(doctype="User", email=OUTSIDER, first_name="QA", user_type="System User",
                   send_welcome_email=0).insert()
    cp = api.create_counterparty(dict(display_name=TAG, kind="Физлицо", legal_name="", inn="",
                                     kpp="", ogrn="", city="", phone="", email=""),
                                 request_id=str(uuid4()), confirm_duplicates=1)["name"]
    cards = {api.CP: cp}
    for dt, create in zip(SALES, (api.create_lead, api.create_deal)):
        pipeline = pipelines.default_pipeline(dt)
        args = dict(counterparty=cp, pipeline=pipeline, status=pipelines.first_stage(dt, pipeline),
                    request_id=str(uuid4()))
        if dt == "CRM Lead":
            args["first_name"] = TAG
        cards[dt] = create(**args)["name"]
        links = dict(reference_doctype=dt, reference_docname=cards[dt])
        frappe.get_doc(doctype="CRM Task", title="Подтвердить встречу", priority="Medium", status="Todo",
                       custom_saures_request_id=str(uuid4()), **links).insert()
        frappe.get_doc(doctype="FCRM Note", title="Дата встречи", content="<p>Четверг</p>", **links).insert()
        frappe.get_doc(doctype="File", is_private=1, file_name=f"qa-{TAG}-{len(cards)}.txt",
                       attached_to_doctype=dt, attached_to_name=cards[dt], content=(TAG + dt).encode()).insert()
    api.add_comment(cp, "Тест единой истории", request_id=str(uuid4()))
    letters(cards)
    call(cards)
    conversations(cards)
    frappe.db.commit()
    return cards


def check(cards):
    protected = {}
    for dt, name in cards.items():
        first = timeline.history(dt, name)
        rows = list(first["items"])
        cp = dt == api.CP
        assert first["more"] == cp, (dt, len(rows))
        if cp:
            assert len(rows) == 50
            second = timeline.history(dt, name, len(rows))
            assert not second["more"]
            rows.extend(second["items"])
            assert timeline.history(dt, name, 50) == second
            assert {r["text"] for r in rows if r["text"].startswith("Архив ")} == {
                f"Архив {i}" for i in range(2, 54)
            }
        keys = [(r["kind"], r["name"]) for r in rows]
        stamps = [get_datetime(r["stamp"]) for r in rows]
        assert len(keys) == len(set(keys)) and stamps == sorted(stamps, reverse=True)
        counts = Counter(row["channel"] for row in rows)
        print(dt, name, len(rows), counts, flush=True)
        for channel in ("Почта", "Файл", "Заметка", "Задача"):
            assert counts[channel] == (2 if cp else 1), channel
        assert counts["WestCall"] == 1 and counts["Комментарий"] >= int(cp)
        assert counts["Telegram"] == (53 if cp else 1) and counts["MAX"] == counts[messenger.BUSINESS] == 1
        for row in first["items"]:
            protected.setdefault(row["kind"], row)
            if row["kind"] == "mail":
                assert mail.attachment(mail.get_mail(row["name"]), row["files"][0]["name"])[1] == TEXT
            if row["kind"] == "call":
                assert row["audio"] and row["text"] == TRANSCRIPT
            if row["kind"] == "message" and row["text"].startswith("Встреча"):
                assert timeline.message(row["dialog"], row["name"]).body == row["text"]
                if row["channel"] == "Telegram":
                    assert row["available"] and row["filename"] == "plan.txt"
        assert not any("blob" in r or "source" in r or "token" in r for r in rows)
    for offset in (-1, "not-a-page", 100001):
        try:
            timeline.history(api.CP, cards[api.CP], offset)
        except frappe.ValidationError:
            frappe.clear_last_message()
        else:
            raise AssertionError("Invalid page accepted")
    frappe.set_user(OUTSIDER)
    restricted = timeline.history(api.CP, cards[api.CP])
    assert not any(r["kind"] in ("mail", "call", "message") for r in restricted["items"])
    assert not restricted["more"]
    for callback, args in (
        (timeline.message, (protected["message"]["dialog"], protected["message"]["name"])),
        (mail.get_mail, (protected["mail"]["name"],)),
        (telephony.call_doc, (protected["call"]["name"],)),
    ):
        try:
            callback(*args)
        except frappe.PermissionError:
            frappe.clear_last_message()
        else:
            raise AssertionError(f"Unexpected read access via {callback.__name__}")
    frappe.set_user("Guest")
    try:
        timeline.history(api.CP, cards[api.CP])
    except frappe.PermissionError:
        print("REC-04 PASS · restricted staff and Guest verified", flush=True)
    else:
        raise AssertionError("Guest access")


if __name__ == "__main__":
    frappe.init("saures-test.localhost", sites_path="sites")
    frappe.connect()
    try:
        assert frappe.conf.saures_local_owner == os.environ["SAURES_OWNER"]
        assert synthetic_site(frappe.local.site, frappe.conf) and frappe.conf.mute_emails
        assert frappe.conf.disable_scheduler and mail_transport.offline_site(frappe.local.site, frappe.conf)
        assert not telephony.network() and not frappe.conf.saures_messenger_network
        frappe.set_user("Administrator")
        if os.environ.get("SAURES_QA_TAG"):
            parent = frappe.db.get_value(api.CP, {"display_name": TAG}, "name")
            assert parent
            records = {api.CP: parent, **{dt: frappe.db.get_value(dt, {api.LINK: parent}, "name") for dt in SALES}}
        else:
            records = seed()
        print("SAURES_QA_TAG", TAG, records, flush=True)
        check(records)
    finally:
        frappe.db.rollback()
        frappe.destroy()
