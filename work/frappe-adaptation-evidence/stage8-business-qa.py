"""Run on a fresh synthetic site with docker compose run --rm -T --no-deps --entrypoint env/bin/python ops -."""
from base64 import b64encode
from datetime import timedelta
import os
from secrets import token_hex
from time import time
from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.utils import now_datetime
from saures_crm import bots, messenger as m

UID = 803
BOT = 100000 + int(token_hex(4), 16)
PEER = 901
CID = "synthetic-connection"
TOKEN = f"{BOT}:{token_hex(24)}"
USER = "business-" + token_hex(4) + "@example.test"
RAW = "Синтетический файл".encode()
calls = []
updates = []
rights = True
enabled = True
bad_receipt = False


def person(number):
    return dict(id=number, first_name="Synthetic", is_bot=number == BOT)


def message(number, sender=PEER, connection=CID, peer=PEER):
    return dict(message_id=number, business_connection_id=connection, date=int(time()),
                chat=dict(id=peer, first_name="Peer", type="private"), text="Synthetic",
                **{"from": person(sender)})


def exchange(channel, token, method, params):
    assert channel == "Telegram" and token == TOKEN
    calls.append(method)
    if method == "getMe":
        data = person(BOT)
    elif method == "getBusinessConnection":
        assert params == {"business_connection_id": CID}
        data = dict(id=CID, user=person(UID), user_chat_id=UID, date=int(time()),
                    is_enabled=enabled, rights=dict(can_reply=rights))
    elif method == "getUpdates":
        assert params["allowed_updates"] == ["business_connection", "business_message",
                                             "edited_business_message", "deleted_business_messages"]
        assert params.get("offset") == (None if updates[0]["update_id"] == 10 else updates[0]["update_id"])
        data = updates
    elif method in ("sendMessage", "sendDocument"):
        assert params["business_connection_id"] == CID and params["chat_id"] == PEER
        data = message(80 + calls.count("sendMessage") + calls.count("sendDocument"), UID)
        if bad_receipt:
            data["business_connection_id"] = "other"
        if method == "sendDocument":
            assert params["document"][0] == "test.txt"
            data["document"] = dict(file_id="file-1", file_unique_id="unique-1", file_name="test.txt",
                                    file_size=len(RAW), mime_type="text/plain")
        elif params.get("reply_parameters"):
            assert params["reply_parameters"]["message_id"] == 1
    else:
        raise AssertionError("Unexpected method")
    return dict(ok=True, result=data)


def reject(call, exc):
    try:
        call()
    except exc:
        frappe.db.rollback()
        return
    raise AssertionError("Expected refusal")


def send(dialog, **kwargs):
    # The synthetic clock moves past the per-account delay, without shortening the 24-hour limit.
    with patch.object(m, "now_datetime", return_value=now_datetime()+timedelta(seconds=2*len(calls)+2)):
        result = m.send(dialog, "Synthetic", str(uuid4()), **kwargs)
    frappe.db.commit()
    return result


def exercise():
    global rights, enabled, bad_receipt
    assert not frappe.db.count(m.ACCOUNT, {"employee": USER})
    frappe.get_doc(dict(doctype="User", email=USER, first_name="Synthetic", user_type="System User",
                        send_welcome_email=0, roles=[dict(role="Sales User")])).insert()
    account = m.save("Business", m.BUSINESS, USER, TOKEN, business_id=CID)
    assert m.check(account)["verified"]
    assert m.toggle(account, 1)["business_reply"]
    plain = m.save("Bot", "Telegram", USER, TOKEN)
    assert not m.check(plain)["verified"]
    frappe.db.commit()
    reject(lambda: m.save("Other", m.BUSINESS, USER, name=account, business_id="other"), frappe.ValidationError)
    assert TOKEN not in str(m.accounts())
    print("IDENTITY: distinct mode, immutable binding, duplicate bot rejected", flush=True)

    updates[:] = [
        dict(update_id=10, business_message=message(1)),
        dict(update_id=11, business_message=message(1)),
        dict(update_id=12, business_message=message(2, connection="other")),
        dict(update_id=13, message=message(3)),
        dict(update_id=14, business_message=message(4, sender=UID)),
        dict(update_id=15, business_message=dict(message(5, sender=UID), sender_business_bot=person(BOT))),
        dict(update_id=16, edited_business_message=dict(message(1), edit_date=int(time())+1, text="Edited")),
        dict(update_id=17, business_message=message(6, peer=999, sender=999)),
    ]
    assert not m.sync(account)["error"]
    frappe.db.commit()
    assert frappe.db.get_value(m.ACCOUNT, account, "cursor") == "18"
    assert frappe.db.count(m.MESSAGE, {"account": account}) == 3
    assert frappe.db.count(m.DIALOG, {"account": account}) == 2
    dialog = frappe.db.get_value(m.DIALOG, {"peer": str(PEER), "account": account}, "name")
    assert frappe.db.get_value(m.DIALOG, dialog, "unread") == 1
    frappe.set_user(USER)
    assert not any("business_id" in row for row in m.accounts())
    assert all(row["channel"] == m.BUSINESS for row in m.dialogs())
    rows = m.thread(dialog)
    assert [row.direction for row in rows].count("out") == 1
    incoming = next(row for row in rows if row.direction == "in")
    assert incoming.body == "Edited"
    frappe.db.commit()
    print("SYNC: private messages, edits, owner, no echoes or foreign data", flush=True)

    assert send(dialog, reply=incoming.name)["status"] == "Принято провайдером"
    assert send(dialog, filename="test.txt", content=b64encode(RAW).decode())["status"] == "Принято провайдером"
    assert calls.count("sendMessage") == calls.count("sendDocument") == 1
    rights = False
    assert send(dialog)["status"] == "Ошибка отправки"
    assert calls.count("sendMessage") == 1
    rights = True
    print("SEND: reply and file, permission enforced", flush=True)

    updates[:] = [dict(update_id=18, deleted_business_messages=dict(
        business_connection_id=CID, chat=message(1)["chat"], message_ids=[1]))]
    m.sync(account)
    frappe.db.commit()
    assert frappe.db.get_value(m.MESSAGE, incoming.name, "status") == m.DELETED
    reject(lambda: m.send(dialog, "Deleted", str(uuid4()), reply=incoming.name), frappe.PermissionError)
    updates[:] = [dict(update_id=19, business_message=message(7))]
    m.sync(account)
    frappe.db.commit()
    bad_receipt = True
    assert send(dialog)["status"] == m.UNKNOWN
    assert calls.count("sendMessage") == 2
    with patch.object(m, "now_datetime", return_value=now_datetime()+timedelta(minutes=5)):
        reject(lambda: m.send(dialog, "Blocked", str(uuid4())), frappe.ValidationError)
    other = frappe.db.get_value(m.DIALOG, {"account": account, "peer": "999"}, "name")
    with patch.object(m, "now_datetime", return_value=now_datetime()+timedelta(hours=25)):
        assert m.send(other, "Expired", str(uuid4()))["status"] == "Ошибка отправки"
    frappe.db.commit()
    assert calls.count("sendMessage") == 2
    print("LIMITS: unknown result blocked, 24-hour window enforced", flush=True)
    updates[:] = [dict(update_id=20, business_connection=dict(
        id=CID, user=person(UID), user_chat_id=UID, date=int(time()), is_enabled=False))]
    assert not m.sync(account)["verified"]
    frappe.db.commit()
    assert frappe.db.get_value(m.ACCOUNT, account, "cursor") == "21"
    frappe.set_user("Administrator")
    assert m.check(account)["verified"]
    m.toggle(account, 1)
    frappe.db.commit()
    enabled = False
    assert not m.sync(account)["verified"]
    frappe.db.commit()
    assert not m._account(account).enabled
    assert frappe.db.get_value(m.ACCOUNT, account, "cursor") == "21"
    print("REVOKE: deletion, ambiguous receipt, no resend, disabled connection", flush=True)


if __name__ == "__main__":
    frappe.init("saures-test.localhost", sites_path="sites")
    frappe.connect()
    assert frappe.conf.saures_local_owner == os.environ["SAURES_OWNER"]
    assert frappe.conf.saures_catalog_test_mode and frappe.conf.disable_scheduler and frappe.conf.pause_scheduler
    assert not frappe.conf.saures_messenger_network and frappe.conf.mute_emails
    frappe.set_user("Administrator")
    try:
        with patch.object(bots, "exchange", exchange):
            exercise()
    finally:
        frappe.destroy()
