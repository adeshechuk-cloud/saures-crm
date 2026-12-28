"""Synthetic B01 data for pre-stage11-qa.cjs. Run via the browser driver only."""
import io
import json
import re
import sys
import wave
from datetime import timedelta
from email.message import EmailMessage
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, "/opt/saures")
import ops


def populate(frappe, tag, password):
    from frappe.utils import now_datetime
    from saures_crm import mail_accounts, mail_receive, messenger as m, pipelines as p, telephony as t
    from saures_crm.counterparty import api, conversion

    def employee(suffix, kind):
        email = f"{tag}-{suffix}@example.test"
        return frappe.get_doc(doctype="User", email=email, first_name=tag + suffix,
                              user_type=kind, send_welcome_email=0).insert()

    operator = employee("staff", "System User")
    assert {"System Manager", "Sales Manager", "Sales User"} <= set(frappe.get_roles(operator.name))
    from frappe.utils.password import update_password
    update_password(operator.name, password)
    guest = employee("visitor", "Website User")
    assert "System Manager" not in frappe.get_roles(guest.name)
    address = tag + "@example.test"

    def party(label, email=""):
        data = dict(kind="Организация", display_name=label, legal_name=label,
                    inn="", kpp="", ogrn="", city="", phone="", email=email)
        return api.create_counterparty(data)["name"]

    cp = party(tag, address)
    other = party(tag + "-separate")
    contacts = [api.create_contact(cp, tag, label, "", "")["name"] for label in ("Red", "Blue")]
    lead = api.create_lead(cp, tag, p.first_stage("CRM Lead", p.default_pipeline("CRM Lead")),
                           contact=contacts[0])["name"]
    first = conversion.convert_to_deal(lead)
    pipe = p.default_pipeline("CRM Deal")
    second = api.create_deal(cp, p.first_stage("CRM Deal", pipe), contact=contacts[1])["name"]
    card = frappe.get_doc("CRM Deal", first)
    alternate = [r.name for r in p.stages("CRM Deal", pipe) if r.name != card.status and r.type in p.OPEN]
    if alternate:
        p.move("CRM Deal", first, str(card.modified), pipe, alternate[0])
    for deal, text in [(first, "red-marker"), (second, "blue-marker")]:
        frappe.get_doc("CRM Deal", deal).add_comment("Comment", text)
    api.add_comment(other, "other-person", request_id=str(uuid4()))
    for i in range(27):
        api.add_comment(cp, f"page-check-{i:02d}", request_id=str(uuid4()))
    task = api.create_task(cp, "QA follow-up", due_date=str(now_datetime().date() + timedelta(days=1)),
                           request_id=str(uuid4()))["name"]

    email = tag + "-mail@example.test"
    box = mail_accounts.save(tag, email, "QA", "imap.example.test", 993, "smtp.example.test", 465,
                             email, "Administrator")
    letter = EmailMessage()
    letter["From"], letter["To"], letter["Subject"] = address, email, "QA-REC-04"
    letter.set_content("QA mail")
    letter.add_attachment(tag.encode(), maintype="text", subtype="plain", filename="qa-proof.txt")
    mailbox = mail_accounts.account(box["name"], active=False)
    raw = letter.as_bytes()
    assert mail_receive.store(mailbox, 1, 1, raw) == 1
    assert mail_receive.store(mailbox, 1, 1, raw) == 0
    settings = frappe._dict(host="qa.example.test")
    t._apply(settings, dict(UID=tag, account=tag, client="000000", via="000111", type="in",
                            start=t.utc_now(), duration="1", record=True), {tag: "Administrator"}, {}, True)
    call = t.call_doc(t._key(settings.host, tag))
    t._bind(call, api.CP, cp)
    t._bind(call, "CRM Deal", first)
    t.save_call(call)
    content = io.BytesIO()
    with wave.open(content, "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", ""))
        wav.writeframes(bytes(16000))
    with patch.object(t.westcall, "recording", return_value=content.getvalue()):
        t._record(settings, call, "QA")
    call.saures_transcript = "QA text synthetic"
    t.save_call(call)

    def incoming(channel, text, owner="Administrator"):
        account = frappe.new_doc(m.ACCOUNT)
        account.update(dict(title=tag + text, channel=channel, employee=owner))
        m._store(account)
        event = dict(peer="2", sender="2", title=tag + text, external_id="1", stamp=t.utc_now(),
                     edited=None, body=text, attachment="", filename="", source="", mime="", size=0)
        m._apply(account, event.copy())
        m._apply(account, event.copy())
        return frappe.db.get_value(m.DIALOG, {"account": account.name}, "name")

    telegram = incoming("Telegram", "QA-TG")
    m.bind(telegram, cp)
    m.link(frappe.db.get_value(m.MESSAGE, {"dialog": telegram}, "name"), "CRM Deal", first)
    dialog = incoming("MAX", "QA-MAX")
    personal = incoming(m.personal.CHANNEL, "QA-PRIVATE", operator.name)
    frappe.set_user(operator.name)
    m.bind(personal, cp)
    frappe.set_user("Administrator")
    return dict(tag=tag, employee=operator.name, existing=guest.name, cp=cp, deal=first, second=second,
                lead=lead, dialog=dialog, private=personal, hidden=frappe.db.get_value(m.MESSAGE, {"dialog": personal}, "name"),
                task=task, call=call.name, moved=bool(alternate))


if __name__ == "__main__":
    conf = ops.site_config()
    if (not __debug__ or ops.SITE != "saures-test.localhost" or conf.get("saures_local_owner") != ops.owner()
            or conf.get("saures_b01") != 1 or conf.get("saures_catalog_test_mode") != 1
            or conf.get("mute_emails") != 1 or conf.get("saures_messenger_network") != 0
            or conf.get("saures_telephony_network") != 0 or not re.fullmatch(r"qa11[a-f0-9]{8}", tag)):
        raise RuntimeError("Require B01 synthetic test")
    db = ops.connect()
    try:
        result = populate(db, tag, password)
        db.db.commit()
        print("QA11", json.dumps(result))
    finally:
        db.db.rollback()
        db.destroy()
