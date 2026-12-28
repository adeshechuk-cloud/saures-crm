"""Run only inside B01 backend: env/bin/python -B apps/saures_crm/tests/b01_history.py."""
import io
import sys
import wave
from datetime import timedelta
from time import monotonic
from unittest.mock import patch
from uuid import uuid4


def exercise(frappe):
    from frappe.utils import now_datetime
    from saures_crm import mail_accounts, mail_receive, messenger, pipelines, telephony
    from saures_crm.counterparty import api, conversion

    suffix = uuid4().hex[:10]
    sender = f"sender-{suffix}@example.invalid"

    def party(label, email):
        return api.create_counterparty(dict(kind="Организация", display_name=label, legal_name=label,
                                           inn="", kpp="", ogrn="", city="", phone="", email=email))["name"]

    cp = party("B01 " + suffix, sender)
    other = party("Other " + suffix, "")
    contacts = [api.create_contact(cp, label, suffix, "", "")["name"] for label in ("First", "Second")]

    def stage(dt):
        return pipelines.first_stage(dt, pipelines.default_pipeline(dt))

    lead = api.create_lead(cp, "Synthetic", stage("CRM Lead"), contact=contacts[0])["name"]
    deal = conversion.convert_to_deal(lead)
    second = api.create_deal(cp, stage("CRM Deal"), contact=contacts[1])["name"]
    frappe.get_doc("CRM Deal", second).add_comment("Comment", "Second deal")
    frappe.get_doc("CRM Deal", deal).add_comment("Comment", "Converted deal")
    frappe.get_doc(dict(doctype="FCRM Note", title="Internal", content="No contact",
                        reference_doctype="CRM Lead", reference_docname=lead)).insert()
    task = api.create_task(cp, "Next step", due_date=str(now_datetime().date() + timedelta(days=1)),
                           request_id=str(uuid4()))["name"]
    api.add_comment(other, "Wrong party", request_id=str(uuid4()))
    api.add_comment(cp, "Встреча", request_id=str(uuid4()))

    email = f"box-{suffix}@example.invalid"
    box = mail_accounts.save("Timeline " + suffix, email, "Agent", "imap.example.invalid", 993,
                             "smtp.example.invalid", 465, email, "Administrator")
    raw = f"From: {sender}\r\nTo: {email}\r\nSubject: B01\r\n\r\nHi!\r\n".encode()
    assert mail_receive.store(mail_accounts.account(box["name"], active=False), "1", "1", raw) == 1

    settings = frappe._dict(host="pbx.example.invalid")
    for kind in ("in", "out", "missed"):
        uid = kind + suffix
        telephony._apply(settings, dict(UID=uid, account="test", client="12345", via="54321", type=kind,
                                       start=telephony.utc_now(), duration="1", record=kind == "in"),
                         {"test": "Administrator"}, {}, True)
        doc = telephony.call_doc(telephony._key(settings.host, uid))
        telephony._bind(doc, api.CP, cp)
        telephony._bind(doc, "CRM Deal", deal)
        telephony.save_call(doc)
        if kind == "in":
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wav:
                wav.setparams((1, 2, 8000, 0, "NONE", ""))
                wav.writeframes(bytes(16000))
            with patch.object(telephony.westcall, "recording", return_value=buf.getvalue()):
                telephony._record(settings, doc, "synthetic")
            assert telephony.audio_bytes(doc) == buf.getvalue()
            doc.saures_transcript = "Synthetic transcript"
            telephony.save_call(doc)

    for channel in ("Telegram", "MAX", messenger.personal.CHANNEL, messenger.BUSINESS):
        account = frappe.new_doc(messenger.ACCOUNT)
        account.update(dict(title="B01 " + suffix, channel="Telegram" if channel == messenger.BUSINESS else channel,
                            business_id=suffix if channel == messenger.BUSINESS else "", employee="Administrator"))
        messenger._store(account)
        message = dict(peer="1", sender="1", title="Synthetic", external_id="1", stamp=telephony.utc_now(),
                       edited=None, body="Входящее", attachment="", filename="", source="", mime="", size=0)
        messenger._apply(account, message.copy())
        messenger._apply(account, message.copy())
        dialog = frappe.db.get_value(messenger.DIALOG, {"account": account.name}, "name")
        messenger.bind(dialog, cp)
        name = frappe.db.get_value(messenger.MESSAGE, {"dialog": dialog}, "name")
        messenger.link(name, "CRM Deal", deal)

    started = monotonic()
    summary = api.interactions(api.CP, cp)
    elapsed = round((monotonic() - started) * 1000)
    events = summary["events"]
    assert summary["next_task"]["task"] == task
    assert summary["last_contact"]["channel"] != "crm"
    assert len({row["id"] for row in events}) == len(events)
    assert {row["channel"] for row in events} == {
        "mail", "call", "crm", "Telegram Bot", "Telegram Personal", "Telegram Business", "MAX"}
    assert {row["event_type"] for row in events} >= {
        "mail", "call", "message", "task", "comment", "note", "change", "conversion"}
    assert all(row["counterparty"] == cp and row["summary"] != "Wrong party" for row in events)
    assert sum(row["event_type"] == "message" for row in events) == 4
    assert {row["status"] for row in events if row["event_type"] == "call"} == {"in", "out", "missed"}
    assert any(row.get("audio") and row.get("transcript") for row in events)
    assert "Synthetic transcript" not in str(summary)
    messages = api.interactions(api.CP, cp, channel="MAX", search="вход")["events"]
    assert len(messages) == 1 and messages[0]["contact"] == contacts[0]
    assert not api.interactions("CRM Deal", second, channel="MAX")["events"]
    converted = api.interactions("CRM Lead", lead)["events"]
    assert any(row["summary"] == "Converted deal" for row in converted)
    assert all(row["summary"] != "Second deal" for row in converted)
    assert not api.interactions("CRM Deal", deal, event_type="note")["events"]
    frappe.set_user("Guest")
    try:
        api.interactions(api.CP, cp)
    except frappe.PermissionError:
        pass
    else:
        raise AssertionError("Guest could read interactions")
    finally:
        frappe.set_user("Administrator")
    print("B01 timeline OK", len(events), "events", elapsed, "ms")


if __name__ == "__main__":
    sys.path.insert(0, "/opt/saures")
    import ops
    conf = ops.site_config()
    if (not __debug__ or ops.SITE != "saures-test.localhost" or conf.get("saures_local_owner") != ops.owner()
            or conf.get("saures_b01") != 1 or conf.get("saures_catalog_test_mode") != 1
            or conf.get("mute_emails") != 1 or conf.get("saures_messenger_network") != 0
            or conf.get("saures_telephony_network") != 0):
        raise RuntimeError("Require isolated synthetic B01")
    frappe = ops.connect()
    try:
        exercise(frappe)
    finally:
        frappe.db.rollback()
        frappe.destroy()
