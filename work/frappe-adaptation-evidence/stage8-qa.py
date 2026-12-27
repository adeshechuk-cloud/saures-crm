"""Synthetic integration only. Run with docker exec -i <QA backend> env/bin/python -."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import os
import sys
from pathlib import Path
from secrets import token_hex
from threading import Barrier
from time import time
import traceback
from unittest.mock import patch
from uuid import uuid4

import frappe
from saures_crm import bots, messenger as msg, pipelines
from saures_crm.counterparty import api

TAG = "qa" + token_hex(4)
USER, OTHER = (TAG + suffix + "@example.test" for suffix in ("a", "b"))
ACCOUNT = "Saures Messenger Account"
BOT_ID = 10000000000 + int(TAG[2:], 16) * 4
TOKENS = [f"{BOT_ID+i}:{token_hex(20)}" for i in range(4)]
CHANNELS = ["Telegram", "Telegram", "MAX", "MAX"]
TEXT = "Привет & <img src=x onerror=alert(1)> 😀"
STAMP = int(time()) - 600
CALLS = []
NAMES = []
MODE = "normal"
BATCH = 0


def event(index, number, edited=False):
    peer = 12345 if number != 3 else 23456
    title = TAG + str(index) + ("-B" if number == 3 else "-A")
    stamp = STAMP + number + index * 100
    body = TEXT if number == 1 else "Изменено" if edited else "Сообщение " + str(number)
    if index < 2:
        message = {"chat": dict(id=peer, type="private", first_name=title),
                   "from": dict(id=peer, first_name=title, is_bot=False), "date": stamp,
                   "message_id": number, "text": body}
        if number == 1:
            message["document"] = {"file_id": "synthetic", "file_unique_id": "file-1"}
        if edited:
            message["edit_date"] = stamp + 300
        return {"update_id": number + 100 * BATCH,
                "edited_message" if edited else "message": message}
    data = dict(mid="mid." + str(number), seq=number, text=body)
    if number == 1:
        data["attachments"] = [{"type": "file"}]
    message = dict(recipient=dict(chat_type="dialog", chat_id=peer),
                   sender=dict(user_id=peer, first_name=title, is_bot=False), timestamp=stamp * 1000, body=data)
    return dict(update_type="message_edited" if edited else "message_created",
                timestamp=(stamp + 300) * 1000, message=message)


def exchange(channel, token, method, params):
    index = TOKENS.index(token)
    assert CHANNELS[index] == channel
    CALLS.append((index, method, params))
    tg = channel == "Telegram"
    if MODE == "auth":
        if tg:
            return dict(ok=False, error_code=401, description=token)
        raise bots.Failure("Ошибка авторизации", revoked=True, rejected=True)
    if MODE == "limit":
        return dict(ok=False, error_code=429, parameters=dict(retry_after=60))
    if MODE == "timeout":
        raise TimeoutError()
    if method == ("getMe" if tg else "/me"):
        assert params == {}
        data = dict(is_bot=True, id=BOT_ID+index) if tg else dict(is_bot=True, user_id=BOT_ID+index)
        data["first_name"] = "QA Bot"
        if MODE == "no_flag":
            del data["is_bot"]
        if MODE == "personal":
            data["is_bot"] = False
        if MODE == "other_id":
            data["user_id"] += 1
    elif method == ("getUpdates" if tg else "/updates"):
        assert params["limit"] == 50 and params["timeout"] == 0
        if BATCH == 3:
            assert not tg and params["marker"] in (51, 52)
            events = [event(index, 2), event(index, 2, True), event(index, 53)]
        elif BATCH == 2:
            assert params["offset" if tg else "marker"] in ((152, 203) if tg else (50, 51))
            events = [event(index, 2), event(index, 2, True), event(index, 52)]
        elif BATCH:
            assert params["offset" if tg else "marker"] == (50 if tg else 49)
            events = [event(index, 2, True), event(index, 50), event(index, 51)]
        else:
            first = event(index, 1)
            events = [first, first] + [event(index, n) for n in range(2, 50)]
        data = events if tg else dict(updates=events, marker=49 + BATCH)
    else:
        assert method == ("sendMessage" if tg else "/messages")
        assert params["chat_id"] == 12345 and params["text"] == TEXT
        assert (params["reply_parameters"]["message_id"] == 1 if tg
                else params["link"] == {"type": "reply", "mid": "mid.1"})
        if tg:
            data = dict(chat=dict(id=12345, type="private"), date=int(time()), message_id=90, text=TEXT)
        else:
            data = dict(message=dict(recipient=dict(chat_id=12345, chat_type="dialog"),
                                     timestamp=int(time()) * 1000, body=dict(mid="mid.90", seq=90, text=TEXT)))
    return dict(ok=True, result=data) if tg else data


def denied(fn, error=frappe.PermissionError):
    try:
        fn()
    except error:
        frappe.db.rollback()
        return
    raise AssertionError("Expected rejection")


def account(index):
    rows = msg.accounts()
    assert all(token not in str(rows) for token in TOKENS)
    return next(r for r in rows if r["name"] == NAMES[index])


def settings():
    global MODE
    for user in (USER, OTHER):
        frappe.get_doc(dict(doctype="User", email=user, first_name=TAG, user_type="System User",
                            send_welcome_email=0, roles=[dict(role="Sales User")])).insert()
    for index, channel in enumerate(CHANNELS):
        name = msg.save(TAG + str(index), channel, USER if index % 2 == 0 else OTHER, TOKENS[index])
        NAMES.append(name)
        assert account(index)["configured"] and not account(index)["verified"]
        value, encrypted = frappe.db.sql("SELECT password, encrypted FROM __Auth WHERE doctype=%s AND name=%s",
                                        (ACCOUNT, name))[0]
        assert encrypted and TOKENS[index] not in value
    assert len(set(NAMES)) == 4 and not CALLS
    frappe.db.commit()
    denied(lambda: msg.save(TAG, "Personal", USER, TOKENS[0]), frappe.ValidationError)
    for index, name in enumerate(NAMES):
        MODE = "auth"
        msg.check(name)
        assert not account(index)["verified"] and account(index)["error"]
        MODE = "normal"
        msg.check(name)
        assert account(index)["verified"] and str(account(index)["external_id"]) == str(BOT_ID+index)
        msg.toggle(name, 1)
        assert account(index)["enabled"]


def rotation():
    global MODE
    name = NAMES[3]
    args = (TAG + "3", "MAX", OTHER)
    for mode in ("no_flag", "personal", "other_id"):
        MODE = mode
        msg.check(name)
        assert not account(3)["verified"] and not account(3)["enabled"]
    MODE = "normal"
    assert msg.save(*args, name=name) == name
    assert frappe.get_doc(ACCOUNT, name).get_password("token") == TOKENS[3]
    frappe.db.commit()
    denied(lambda: msg.save(*args, token="invalid", name=name), frappe.ValidationError)
    TOKENS[3] = token_hex(24)
    assert msg.save(*args, token=TOKENS[3], name=name) == name
    assert not account(3)["verified"] and not account(3)["enabled"]
    assert msg.check(name)["verified"] and CALLS[-1] == (3, "/me", {})
    msg.toggle(name, 1)


def sync():
    global BATCH
    for batch in (0, 1):
        BATCH = batch
        for name in NAMES:
            msg.sync(name)
    rows = [r for r in msg.dialogs() if r["account"] in NAMES]
    assert len(rows) == 8 and all(r["unread"] and not r["cp"] for r in rows)
    assert sorted(r["unread"] for r in rows) == [1] * 4 + [50] * 4
    for index, name in enumerate(NAMES):
        dialog = next(r for r in rows if r["account"] == name and str(r["peer"]) == "12345")
        DIALOGS.append(dialog["name"])
        messages = msg.thread(dialog["name"])
        assert len(messages) == 50 and len({r["name"] for r in messages}) == 50
        assert all(r["direction"] == "in" for r in messages)
        assert sum(bool(r["edited"]) and r["body"] == "Изменено" for r in messages) == 1
        first = next(r for r in messages if r["body"] == TEXT)
        assert first["attachment"]
        FIRST.append(first["name"])
    assert len(set(FIRST)) == 4
    assert all(not r["unread"] for r in msg.dialogs() if r["name"] in DIALOGS)
    frappe.db.commit()
    denied(lambda: msg.send(DIALOGS[0], TEXT, str(uuid4()), FIRST[1]))
    denied(lambda: msg.send(DIALOGS[0], "x" * 4001, str(uuid4())), frappe.ValidationError)


def concurrent_sync():
    global BATCH
    previous = frappe.db.count(msg.MESSAGE, {"dialog": DIALOGS[2]})
    assert previous in (50, 51)
    BATCH = previous - 48
    gate = Barrier(2)

    def worker(_):
        frappe.init("saures-test.localhost", sites_path="sites")
        frappe.connect()
        try:
            frappe.set_user("Administrator")
            gate.wait(10)
            result = msg.sync(NAMES[2])
            frappe.db.commit()
            return result["error"]
        finally:
            frappe.destroy()

    with ThreadPoolExecutor(2) as pool:
        assert not any(pool.map(worker, range(2)))
    frappe.db.rollback()
    row = next(r for r in msg.dialogs() if r["name"] == DIALOGS[2])
    assert row["unread"] == previous - 49
    assert frappe.db.count(msg.MESSAGE, {"dialog": DIALOGS[2]}) == previous + 1
    assert next(r for r in msg.thread(DIALOGS[2]) if r["edited"])["body"] == "Изменено"


def sending():
    global MODE
    for index in range(4):
        MODE = "timeout" if index == 1 else "normal"
        args = (DIALOGS[index], TEXT, str(uuid4()), FIRST[index])
        before = len(CALLS)
        result = msg.send(*args)
        assert result["status"] == (msg.UNKNOWN if index == 1 else "Принято провайдером")
        assert msg.send(*args) == result and len(CALLS) == before + 1
        frappe.db.commit()
        denied(lambda: msg.send(DIALOGS[index], "Другой текст", args[2], FIRST[index]), api.SauresConflict)
        assert len(CALLS) == before + 1
        assert CALLS[-1][0] == index
        rows = msg.thread(DIALOGS[index])
        outbound = [r for r in rows if r["direction"] == "out"]
        assert len(outbound) == 1 and outbound[0]["name"] == result["name"]
        assert outbound[0]["body"] == TEXT and outbound[0]["reply"]
        assert msg.thread(DIALOGS[index], offset=50)[0]["name"] == FIRST[index]
    MODE = "normal"
    frappe.db.commit()
    denied(lambda: msg.send(DIALOGS[1], TEXT, str(uuid4())), frappe.ValidationError)
    assert len(CALLS) == before + 1


def links():
    cp = api.create_counterparty(dict(display_name=TAG, kind="Физлицо", legal_name="", inn="",
                                      kpp="", ogrn="", city="", phone="", email=""),
                                 request_id=str(uuid4()), confirm_duplicates=1)["name"]
    msg.bind(DIALOGS[0], cp)
    assert next(r for r in msg.dialogs() if r["name"] == DIALOGS[0])["cp"] == cp
    assert any(r["dialog"] == DIALOGS[0] for r in msg.history(api.CP, cp))
    for dt, create in (("CRM Lead", api.create_lead), ("CRM Deal", api.create_deal)):
        pipeline = pipelines.default_pipeline(dt)
        args = dict(counterparty=cp, status=pipelines.first_stage(dt, pipeline),
                    pipeline=pipeline, request_id=str(uuid4()))
        if dt == "CRM Lead":
            args["first_name"] = TAG
        target = create(**args)["name"]
        msg.link(FIRST[0], dt, target)
        assert [r["name"] for r in msg.history(dt, target)] == [FIRST[0]]
    args = (FIRST[0], TAG, (date.today() + timedelta(days=2)).isoformat())
    task = msg.task(*args)
    assert task == msg.task(*args) and frappe.db.count("CRM Task", {"name": task}) == 1
    print("Browser", TAG, DIALOGS[0], cp, flush=True)


def access():
    before = len(CALLS)
    frappe.set_user("Guest")
    denied(msg.dialogs)
    denied(lambda: msg.thread(DIALOGS[0]))
    frappe.set_user(OTHER)
    denied(lambda: msg.check(NAMES[0]))
    denied(lambda: msg.toggle(NAMES[0], 0))
    denied(lambda: msg.thread(DIALOGS[0]))
    denied(lambda: msg.send(DIALOGS[0], TEXT, str(uuid4())))
    denied(lambda: msg.task(FIRST[0], TAG, ""))
    assert {r["account"] for r in msg.dialogs()}.isdisjoint({NAMES[0], NAMES[2]})
    frappe.set_user("Administrator")
    assert len(CALLS) == before


def failures():
    global MODE
    msg.toggle(NAMES[3], 0)
    assert not account(3)["enabled"]
    frappe.db.commit()
    before = len(CALLS)
    denied(lambda: msg.sync(NAMES[3]), frappe.ValidationError)
    assert len(CALLS) == before
    msg.toggle(NAMES[3], 1)
    MODE = "auth"
    msg.sync(NAMES[3])
    assert not account(3)["verified"]
    MODE = "normal"
    msg.check(NAMES[3])
    msg.toggle(NAMES[3], 1)
    assert account(3)["enabled"] and account(3)["verified"]
    MODE = "limit"
    msg.sync(NAMES[1])
    assert account(1)["error"] and frappe.db.get_value(ACCOUNT, NAMES[1], "retry_at")
    MODE = "normal"
    frappe.db.commit()
    before = len(CALLS)
    denied(lambda: msg.sync(NAMES[1]), frappe.ValidationError)
    assert len(CALLS) == before
    msg.forget(NAMES[3])
    assert not account(3)["configured"] and not account(3)["enabled"]


def resume(tag):
    global TAG, USER, OTHER, BOT_ID
    TAG = tag
    BOT_ID = int(frappe.db.get_value(ACCOUNT, {"title": TAG + "0"}, "external_id"))
    USER, OTHER = (TAG + suffix + "@example.test" for suffix in ("a", "b"))
    for index in range(4):
        name = frappe.db.get_value(ACCOUNT, {"title": TAG + str(index)}, "name")
        NAMES.append(name)
        TOKENS[index] = frappe.get_doc(ACCOUNT, name).get_password("token")
    if len(sys.argv) < 3:
        assert not frappe.db.count(msg.DIALOG, {"account": ["in", NAMES]})
        return
    for name in NAMES:
        dialog = frappe.db.get_value(msg.DIALOG, {"account": name, "peer": "12345"}, "name")
        DIALOGS.append(dialog)
        FIRST.append(frappe.db.get_value(msg.MESSAGE, {"dialog": dialog, "attachment": ["is", "set"]}, "name"))
    assert all(FIRST) and all(DIALOGS)


DIALOGS, FIRST = [], []
if __name__ == "__main__":
    frappe.init("saures-test.localhost", sites_path="sites")
    frappe.connect()
    assert frappe.conf.get("saures_catalog_test_mode") == 1
    assert frappe.conf.get("saures_local_owner") == os.environ["SAURES_OWNER"]
    assert frappe.conf.get("mute_emails") and frappe.conf.get("disable_scheduler")
    assert frappe.conf.get("saures_messenger_network") != 1
    frappe.set_user("Administrator")
    try:
        for channel, token, method in (("Telegram", TOKENS[0], "getMe"), ("MAX", TOKENS[2], "/me")):
            denied(lambda: bots.exchange(channel, token, method, {}), bots.Failure)
        with patch.object(bots, "exchange", exchange):
            if len(sys.argv) >= 2:
                resume(sys.argv[1])
            else:
                for fn in (settings, rotation):
                    print("CHECK", fn.__name__, flush=True)
                    fn()
                    frappe.db.commit()
                    print("OK", fn.__name__, flush=True)
            checks = (sync, concurrent_sync, sending, links, access, failures)
            if len(sys.argv) == 3:
                checks = checks[[fn.__name__ for fn in checks].index(sys.argv[2]):]
            for fn in checks:
                print("CHECK", fn.__name__, flush=True)
                fn()
                frappe.db.commit()
                print("OK", fn.__name__, flush=True)
        msg.check(NAMES[2])
        assert account(2)["error"] and not account(2)["verified"] and not account(2)["enabled"]
        frappe.db.commit()
        print("OK network disabled", flush=True)
        for kind in (msg.ACCOUNT, msg.DIALOG, msg.MESSAGE):
            field = "name" if kind == msg.ACCOUNT else "account"
            print(kind, frappe.db.count(kind, {field: ["in", NAMES]}), flush=True)
    except Exception as exc:
        frappe.db.rollback()
        print("FAIL", type(exc).__name__, flush=True)
        for frame in traceback.extract_tb(exc.__traceback__):
            print(Path(frame.filename).name, frame.lineno, frame.name, flush=True)
        raise SystemExit(1) from None
    finally:
        frappe.destroy()
