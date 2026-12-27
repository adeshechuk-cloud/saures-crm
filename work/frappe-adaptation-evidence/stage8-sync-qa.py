"""Run after stage10-scheduler.py, only on the fresh internal stage 8 site."""
import os
from datetime import timedelta
from uuid import uuid4
from unittest.mock import patch

import frappe
from frappe.utils.background_jobs import get_job, get_queue, start_worker
from frappe.utils import now_datetime
from saures_crm import bots, messenger as m


def start():
    frappe.init("saures-test.localhost", sites_path="sites")
    frappe.connect()
    assert frappe.conf.saures_local_owner == os.environ["SAURES_OWNER"]
    assert frappe.conf.saures_catalog_test_mode and frappe.conf.mute_emails
    assert frappe.conf.disable_scheduler and frappe.conf.pause_scheduler
    assert not frappe.conf.saures_messenger_scheduler and not frappe.conf.saures_messenger_network
    assert not frappe.db.get_single_value("System Settings", "enable_scheduler")
    frappe.set_user("Administrator")


def reject(call, exc):
    try:
        call()
    except exc:
        frappe.db.rollback()
        return
    raise AssertionError("Expected refusal")


def send_checks():
    calls = []

    def lost(channel, token, method, params):
        assert method in ("sendMessage", "/messages")
        calls.append(channel)
        raise TimeoutError()

    with patch.object(bots, "exchange", lost):
        for channel, decision in (("Telegram", "found"), ("MAX", "absent")):
            account = frappe.db.get_value(m.ACCOUNT, {"channel": channel}, "name")
            dialog = frappe.db.get_value(m.DIALOG, {"account": account}, "name")
            args = (dialog, "Synthetic timeout", str(uuid4()))
            frappe.set_user("scheduler@example.test")
            first = m.send(*args)
            assert first["status"] == m.UNKNOWN
            frappe.db.commit()
            assert m.send(*args) == first
            reject(lambda: m.send(dialog, "Blocked", str(uuid4())), frappe.ValidationError)
            name = first["name"]
            frappe.set_user("Administrator")
            result = m.reconcile(name, decision)
            frappe.db.commit()
            assert result["status"] == m.REVIEWED[decision]
            assert m.reconcile(name, decision) == result
            reject(lambda: m.reconcile(name, "absent" if decision == "found" else "found"), m.api.SauresConflict)
            frappe.set_user("scheduler@example.test")
            assert m.send(*args) == result
            frappe.db.commit()
            frappe.set_user("Administrator")
            assert frappe.db.exists("Version", {"ref_doctype": m.MESSAGE, "docname": name,
                                                "owner": "Administrator"})
            assert not frappe.db.get_value(m.MESSAGE, name, "external_id")
            print("RECONCILE", channel, decision, flush=True)
        assert calls == ["Telegram", "MAX"]

    # A worker may find a durable reservation without a response after a crash.
    for channel in ("Telegram", "MAX"):
        account = frappe.db.get_value(m.ACCOUNT, {"channel": channel}, "name")
        dialog = frappe.db.get_value(m.DIALOG, {"account": account}, "name")
        doc = frappe.new_doc(m.MESSAGE)
        doc.update(dict(dialog=dialog, account=account, operation=str(uuid4()), body="Synthetic reservation",
                        direction="out", actor="Administrator", stamp=now_datetime()-timedelta(minutes=6),
                        status=m.PENDING))
        m._store(doc)
    frappe.db.commit()


def status():
    names = frappe.get_all(m.ACCOUNT, fields=["channel", "cursor", "enabled", "sync_failures"], order_by="channel")
    print("STATE", [tuple(row.values()) for row in names], flush=True)
    for row in names:
        assert row.enabled and str(row.cursor) == ("11" if row.channel == "Telegram" else "25")
    assert frappe.db.count(m.MESSAGE, {"direction": "in"}) == 2
    for value in m.REVIEWED.values():
        assert frappe.db.count(m.MESSAGE, {"status": value}) == 1
    assert frappe.db.count(m.MESSAGE, {"direction": "out"}) == 4


def arm():
    frappe.conf.update(saures_messenger_scheduler=1, disable_scheduler=0, pause_scheduler=0)
    frappe.db.set_single_value("System Settings", "enable_scheduler", 1)
    frappe.db.commit()


def stop():
    frappe.db.set_single_value("System Settings", "enable_scheduler", 0)
    frappe.db.commit()


def prepare():
    send_checks()
    status()
    arm()
    try:
        m.tick()
        m.tick()
        queue = get_queue(m.SYNC_QUEUE)
        assert queue.count == 1
        job = get_job("saures-messenger-sync")
        assert job.is_queued and job.origin == queue.name
        assert job.kwargs["kwargs"] == {"site_id":m._site_id()}
        print("QUEUED", queue.name, "1 task, no delivery data", flush=True)
    finally:
        stop()


def restored():
    status()
    assert get_queue(m.SYNC_QUEUE).count == 0
    assert not frappe.db.count(m.MESSAGE, {"status": m.PENDING})
    assert frappe.db.count(m.MESSAGE, {"status": m.UNKNOWN}) == 2
    m.tick()
    assert get_queue(m.SYNC_QUEUE).count == 0
    print("RESTORED: no automatic polling or delivery", flush=True)


def restart():
    status()
    queue = get_queue(m.SYNC_QUEUE)
    assert queue.count == 1
    original = get_job("saures-messenger-sync")
    assert original.is_queued
    original.delete()
    assert queue.count == 0
    arm()
    try:
        # Only a new poll may be reconstructed, never an outgoing operation.
        m.tick()
        job = get_job("saures-messenger-sync")
        assert job.is_queued and job.enqueued_at != original.enqueued_at
        assert queue.count == 1
        print("REQUEUED after loss of Redis job", flush=True)
    finally:
        stop()


def consume(resume=False):
    from pathlib import Path
    import json
    from time import time
    site = Path("sites/saures-test.localhost/site_config.json")
    raw = site.read_bytes()

    def incoming(channel, token, method, params):
        if channel == "Telegram":
            assert method == "getUpdates" and params["offset"] == 11
            message = dict(message_id=90, date=int(time()), text="Synthetic",
                           chat=dict(id=112, type="private", first_name="Synthetic"),
                           **{"from": dict(id=112, is_bot=False, first_name="Synthetic")})
            return dict(ok=True, result=[dict(update_id=10, message=message)])
        assert method == "/updates" and params["marker"] == 25
        if resume:
            return dict(marker=26, updates=[])
        raise bots.Failure("Synthetic limit", retry=3600)

    arm()
    try:
        if resume:
            account = m._account(frappe.db.get_value(m.ACCOUNT, {"channel": "MAX"}, "name"))
            assert account.retry_at > now_datetime()
            with patch.object(bots, "exchange", side_effect=AssertionError) as request:
                m._poll(account.name)
                request.assert_not_called()
            # Move only the test clock past the provider delay.
            m.now_datetime = lambda: account.retry_at + timedelta(seconds=1)
            m.tick()
        config = json.loads(raw)
        config.update(saures_messenger_scheduler=1, disable_scheduler=0, pause_scheduler=0)
        site.write_text(json.dumps(config))
        frappe.destroy()
        os.chdir("sites")
        with patch.object(bots, "exchange", incoming):
            start_worker(queue=m.SYNC_QUEUE, quiet=True, burst=True)
    finally:
        os.chdir("..")
        site.write_bytes(raw)
        frappe.destroy()
        frappe.init("saures-test.localhost", sites_path="sites")
        frappe.connect()
        stop()
        frappe.destroy()
    start()
    if not resume:
        status()
    assert get_job("saures-messenger-sync").is_finished
    assert frappe.db.count(m.MESSAGE, {"status": m.UNKNOWN}) == 2
    assert not frappe.db.count(m.MESSAGE, {"status": m.PENDING})
    failed = frappe.get_doc(m.ACCOUNT, frappe.db.get_value(m.ACCOUNT, {"channel":"MAX"}, "name"))
    if resume:
        assert not failed.error and not failed.retry_at and failed.sync_failures == 0
        assert str(failed.cursor) == "26"
        assert frappe.db.count(m.MESSAGE, {"direction": "in"}) == 2
        assert frappe.db.count(m.MESSAGE, {"direction": "out"}) == 4
        print("RESUMED: MAX marker 26, no duplicates", flush=True)
        return
    assert failed.sync_failures == 1 and failed.retry_at > now_datetime()
    print("WORKER: duplicate ignored; MAX backoff, Telegram cursor, no delivery", flush=True)


def crash():
    """Interrupt only the disposable RQ work horse, after a write and before commit."""
    from pathlib import Path
    from time import time
    import json
    import signal

    site = Path("sites/saures-test.localhost/site_config.json")
    raw = site.read_bytes()
    parent = os.getpid()
    original = m._apply

    def interrupt(account, event):
        original(account, event)
        if account.channel == "Telegram":
            assert os.getpid() != parent and os.getppid() == parent
            os.kill(os.getpid(), signal.SIGKILL)

    def incoming(channel, token, method, params):
        if channel == "MAX":
            assert method == "/updates" and params["marker"] == 26
            return dict(marker=26, updates=[])
        assert method == "getUpdates" and params["offset"] == 11
        message = dict(message_id=91, date=int(time()), text="After restart",
                       chat=dict(id=112, type="private", first_name="Synthetic"),
                       **{"from": dict(id=112, is_bot=False, first_name="Synthetic")})
        return dict(ok=True, result=[dict(update_id=11, message=message)])

    def verify(expected, cursor):
        account = m._account(frappe.db.get_value(m.ACCOUNT, {"channel": "Telegram"}, "name"))
        assert str(account.cursor) == cursor
        assert frappe.db.count(m.MESSAGE, {"account": account.name, "direction": "in"}) == expected
        assert frappe.db.count(m.MESSAGE, {"direction": "out"}) == 4
        assert frappe.db.count(m.MESSAGE, {"status": m.UNKNOWN}) == 2

    verify(1, "11")
    arm()
    try:
        config = json.loads(raw)
        config.update(saures_messenger_scheduler=1, disable_scheduler=0, pause_scheduler=0)
        site.write_text(json.dumps(config))
        for first in (True, False):
            m.tick()
            frappe.destroy()
            os.chdir("sites")
            try:
                with patch.object(bots, "exchange", incoming), patch.object(m, "_apply", interrupt if first else original):
                    start_worker(queue=m.SYNC_QUEUE, quiet=True, burst=True)
            finally:
                os.chdir("..")
            frappe.init("saures-test.localhost", sites_path="sites")
            frappe.connect()
            frappe.set_user("Administrator")
            job = get_job("saures-messenger-sync")
            if first:
                assert job.is_failed
                verify(1, "11")
                print("CRASH: rollback of partial batch, offset 11", flush=True)
            else:
                assert job.is_finished
                verify(2, "12")
                print("RECOVERED: offset 12, new message exactly once", flush=True)
    finally:
        site.write_bytes(raw)
        frappe.destroy()
        frappe.init("saures-test.localhost", sites_path="sites")
        frappe.connect()
        stop()
        frappe.destroy()


if __name__ == "__main__":
    import sys
    start()
    try:
        {"prepare": prepare, "restart": restart, "restored": restored, "consume": consume,
         "resume": lambda: consume(True), "crash": crash}[sys.argv[1]]()
    finally:
        frappe.destroy()
