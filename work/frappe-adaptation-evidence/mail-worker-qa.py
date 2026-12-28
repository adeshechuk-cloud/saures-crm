from contextlib import ExitStack, suppress
from datetime import timedelta
import importlib.util
import os
from pathlib import Path
import signal
import sys
import time
import traceback
from unittest.mock import patch

import frappe
from frappe.utils import scheduler
from frappe.utils.background_jobs import start_worker
from frappe.utils import now_datetime
from saures_crm import mail, mail_accounts, mail_transport
from saures_crm.counterparty import api


def fixture(name):
    spec = importlib.util.spec_from_file_location(name, Path("/tmp/evidence") / (name + "-qa.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


email = fixture("stage6")
email.frappe = frappe
email.mail, email.accounts, email.transport, email.api = mail, mail_accounts, mail_transport, api
SITE = email.SITE
JOB = "Scheduled Job Type"
LOG = "Scheduled Job Log"
METHODS = ("saures_crm.mail.background_tick",)
EVENTS = Path("/tmp/saures-worker-events")
WORKERS = []


def connect():
    frappe.init(SITE)
    frappe.connect()
    assert frappe.conf.saures_local_owner == os.environ["SAURES_OWNER"]
    assert frappe.conf.saures_catalog_test_mode == 1
    assert not any(frappe.conf.get(k) for k in ("saures_telephony_network", "saures_messenger_network"))
    frappe.set_user("Administrator")


def event(name):
    with EVENTS.open("a") as out:
        out.write(name + "\n")


def events():
    return EVENTS.read_text().splitlines()


def kill_after(name):
    event(name + "-accepted")
    os.kill(os.getpid(), signal.SIGKILL)


def smtp_data(client, raw):
    answer = smtp_original(client, raw)
    assert answer[0] == 250
    event("smtp")
    if "crash-mail" in events() and "smtp-accepted" not in events():
        kill_after("smtp")
    return answer


def queue_message():
    row = email.make_draft(cc="", bcc="")
    mail.send(row["name"])
    return row["name"]


def launch(fn):
    pid = os.fork()
    if not pid:
        try:
            fn()
        except BaseException:
            traceback.print_exc()
        finally:
            os._exit(1)
    WORKERS.append(pid)
    return pid


def stop(pid, force=False):
    with suppress(ProcessLookupError):
        os.kill(pid, signal.SIGKILL if force else signal.SIGTERM)
    with suppress(ChildProcessError):
        os.waitpid(pid, 0)
    WORKERS.remove(pid)


def worker():
    with patch("frappe.utils.background_jobs.set_niceness"):
        start_worker(queue="default", quiet=True)


def state(message):
    return frappe.db.get_value(mail.COMM, message, "saures_phase")


def wait_for(check, description, timeout=1800):
    deadline = time.monotonic() + timeout
    connect()
    try:
        while time.monotonic() < deadline:
            frappe.db.rollback()
            if check():
                print("PASS", description, flush=True)
                return
            time.sleep(5)
    finally:
        frappe.destroy()
    raise AssertionError("Timeout " + description + " " + str(events()))


def run():
    connect()
    assert scheduler.is_scheduler_inactive(verbose=False)
    assert frappe.conf.mute_emails and frappe.conf.disable_scheduler and frappe.conf.pause_scheduler
    assert mail_transport.offline_site(SITE, frappe.conf)
    assert not frappe.db.get_single_value("System Settings", "enable_scheduler")
    jobs = frappe.get_all(JOB, fields=["name", "method", "stopped", "cron_format", "create_log", "last_execution"])
    chosen = [row for row in jobs if row.method in METHODS]
    assert len(chosen) == 1 and all(row.cron_format == "*/5 * * * *" for row in chosen)

    assert not frappe.db.count(mail.QUEUE, {"status": ["in", ["Not Sent", "Sending"]]})
    email.main = email.create_account()["name"]
    assert mail_accounts.check(email.main)["status"] == "connected"
    mail_accounts.toggle(email.main, 1, sync=1, history="7")
    sender = "known" + email.TAG + email.DOMAIN
    email.person = email.cp(sender, "A")
    email.messages[2] = email.message("first", sender)
    email.messages[3] = b"Subject: missing sender\r\n\r\ninvalid\r\n"
    email.messages[4] = email.message("reply", sender, reply=True)
    first = queue_message()
    frappe.db.commit()
    print("TAG", email.TAG, "account", email.main, "counterparty", email.person, flush=True)
    original_init = frappe.init

    def init(*args, **kwargs):
        original_init(*args, **kwargs)
        if not frappe.local.site:
            return
        assert frappe.local.site == SITE and frappe.conf.saures_local_owner == os.environ["SAURES_OWNER"]
        assert mail_transport.offline_site(SITE, frappe.conf)
        assert not any(frappe.conf.get(k) for k in ("saures_telephony_network", "saures_messenger_network"))
        # Only in the isolated scheduler and RQ children. No modification of site configuration.
        frappe.conf.update(mute_emails=0, disable_scheduler=0, pause_scheduler=0)

    try:
        for row in jobs:
            frappe.db.set_value(JOB, row.name, "stopped", int(row.method not in METHODS))
        for row in chosen:
            frappe.db.set_value(JOB, row.name, dict(create_log=1, cron_format="* * * * *",
                                                     last_execution=now_datetime() - timedelta(minutes=6)))
        scheduler.enable_scheduler()
        frappe.clear_cache()
        frappe.db.commit()
        frappe.destroy()
        with (patch.object(frappe, "init", init), patch.object(scheduler, "get_scheduler_tick", return_value=20)):

            launch(scheduler.start_scheduler)
            active = launch(worker)
            wait_for(lambda: state(first) == "Sent" and len(email.inbox()) == 2, "worker delivered and synced")
            connect()
            box = frappe.get_doc("Email Account", email.main)
            assert str(box.saures_uid) == "4" and str(box.saures_validity) == "41"
            rows = email.inbox()
            assert len(rows) == 2 and {r["message_id"].strip("<>") for r in rows} == {
                k + "." + email.TAG + email.DOMAIN for k in ("first", "reply")}
            errors = email.account(email.main)["errors"]
            assert sum(e.get("uid") == 3 and e["category"] == "rejected" for e in errors) == 1
            original = next(r for r in rows if r["files"])
            email.file_check(original)
            print("UID 2,4 stored, UID 3 rejected once, cursor 4, attachment verified", flush=True)
            assert frappe.db.count(LOG, {"scheduled_job_type": chosen[0].name, "status": "Complete"})
            broken, pending = queue_message(), queue_message()
            frappe.db.commit()
            event("crash-mail")
            frappe.destroy()
            wait_for(lambda: "smtp-accepted" in events() and state(broken) == "Sending",
                     "SMTP 250 received, RQ child killed")
            time.sleep(3)
            stop(active, force=True)
            # Only the replacement worker can import this UID. The peer runs
            # in the parent and exposes the new message on the next SEARCH.
            email.messages[5] = email.message("restart", sender)
            active = launch(worker)
            wait_for(lambda: state(broken) == "Unknown" and state(pending) == "Sent"
                     and len(email.inbox()) == 3, "new worker received UID 5 and recovered SMTP")
            connect()
            box = frappe.get_doc("Email Account", email.main)
            assert str(box.saures_uid) == "5" and str(box.saures_validity) == "41"
            rows = email.inbox()
            assert len(rows) == 3 and {r["message_id"].strip("<>") for r in rows} == {
                k + "." + email.TAG + email.DOMAIN for k in ("first", "reply", "restart")}
            assert mail.sync(email.main) == {"count": 0, "skipped": 0}
            assert len(email.inbox()) == 3
            assert sum(e.get("uid") == 3 for e in email.account(email.main)["errors"]) == 1
            assert len(email.delivered) == events().count("smtp") == 3
            ids = [msg["Message-ID"].strip("<>") for _, msg in email.delivered]
            assert len(set(ids)) == 3
            for msg, phase, status in ((first, "Sent", "Sent"), (broken, "Unknown", "Error"),
                                       (pending, "Sent", "Sent")):
                assert state(msg) == phase
                assert frappe.db.count(mail.QUEUE, {"communication": msg, "status": status}) == 1
                assert frappe.db.get_value(mail.COMM, msg, "message_id").strip("<>") in ids
            print("IMAP 3 unique IDs, cursor 5, repeat 0 new 0 rejected", flush=True)
            print("SMTP 3 unique IDs, phases Sent Unknown Sent", flush=True)
    finally:
        for pid in reversed(WORKERS.copy()):
            stop(pid, force=True)
        frappe.destroy()
        connect()
        scheduler.disable_scheduler()
        for row in jobs:
            frappe.db.set_value(JOB, row.name, "stopped", row.stopped)
        for row in chosen:
            frappe.db.set_value(JOB, row.name, dict(cron_format=row.cron_format, create_log=row.create_log))
        frappe.clear_cache()
        frappe.db.commit()
        assert scheduler.is_scheduler_inactive(verbose=False)
        assert frappe.conf.mute_emails and frappe.conf.disable_scheduler and frappe.conf.pause_scheduler
        assert not frappe.db.get_single_value("System Settings", "enable_scheduler")
        frappe.destroy()
        print("Scheduler disabled, original flags restored", flush=True)


if __name__ == "__main__":
    os.chdir("sites")
    assert {p.parent.name for p in Path(".").glob("*/site_config.json")} == {SITE}
    EVENTS.touch(exist_ok=False)
    smtp_original = mail_transport._SMTP.data
    with ExitStack() as stack:
        trust = stack.enter_context(email.peers())
        stack.enter_context(trust)
        stack.enter_context(patch.object(mail_transport._SMTP, "data", smtp_data))
        stack.enter_context(patch.object(mail_transport, "public_endpoint", side_effect=AssertionError("network")))
        run()
