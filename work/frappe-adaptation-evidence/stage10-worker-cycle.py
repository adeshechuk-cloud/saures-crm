"""Only on a new, owned, headless synthetic site. No external transport or credentials."""
from contextlib import ExitStack, suppress
from datetime import timedelta
import importlib.util
import os
from pathlib import Path
import signal
import sys
from zoneinfo import ZoneInfo
import time
import traceback
from unittest.mock import patch

import frappe
from frappe.utils import scheduler
from frappe.utils.background_jobs import start_worker
from frappe.utils import now_datetime
from saures_crm import mail, mail_accounts, mail_transport, speech, telephony
from saures_crm.counterparty import api


def fixture(name):
    spec = importlib.util.spec_from_file_location(name, Path("/tmp/evidence") / (name + "-qa.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


email = fixture("stage6")
phone = fixture("stage7")
email.mail, email.accounts, email.transport, email.api = mail, mail_accounts, mail_transport, api
SITE = email.SITE
JOB = "Scheduled Job Type"
LOG = "Scheduled Job Log"
METHODS = ("saures_crm.mail.background_tick", "saures_crm.telephony.tick", "saures_crm.speech.tick")
EVENTS = Path("/tmp/saures-worker-events")
WORKERS = []
RECOVER = sys.argv[1:] == ["recover"]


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


def https(host, path, method, headers, body, limit):
    assert host in (phone.HOST, speech.STT, speech.OPERATIONS)
    if host == phone.HOST:
        event("audio" if method == "GET" else "pbx")
    elif method == "POST":
        event("submit")
    else:
        event("poll" if host == speech.OPERATIONS else "result")
    result = phone.transport(host, path, method, headers, body, limit)
    if method == "POST" and host == speech.STT and "crash-speech" in events():
        kill_after("speech")
    return result


def smtp_data(client, raw):
    answer = smtp_original(client, raw)
    assert answer[0] == 250
    event("smtp")
    if "crash-mail" in events() and "smtp-accepted" not in events():
        kill_after("smtp")
    return answer


def claim(queue):
    result = claim_original(queue)
    if result and "crash-claim" in events() and "claim" not in events():
        event("claim")
        os.kill(os.getpid(), signal.SIGKILL)
    return result


def queue_message():
    row = email.make_draft(cc="", bcc="")
    mail.send(row["name"])
    return row["name"]


def setup():
    assert not frappe.db.count(mail.QUEUE) and not frappe.db.count(speech.OP)
    assert not frappe.db.count(telephony.CALL, {"medium": "WestCall"})
    email.main = email.create_account()["name"]
    assert mail_accounts.check(email.main)["status"] == "connected"
    mail_accounts.toggle(email.main, 1, sync=1, history="7")
    email.person = email.cp("known" + email.TAG + email.DOMAIN, "A")
    email.messages[2] = email.message("incoming", "known" + email.TAG + email.DOMAIN)
    sent = queue_message()
    phone.settings()
    telephony.sync("new")
    telephony.save(dict(interval=5, auto_audio=1, auto=1, auto_users=[phone.USER],
                        auto_types=["Incoming"], min_seconds=1))
    time.sleep(2)
    phone.TIME = telephony.utc_now()
    phone.UPDATED = True
    phone.IDENTIFIERS = phone.IDENTIFIERS[:2]
    # The first simulated call occurs after activation. Initial polling is due immediately.
    cfg = telephony.settings(lock=True)
    cfg.last_poll = phone.TIME - timedelta(minutes=6)
    telephony.save_settings(cfg)
    frappe.db.commit()
    assert not frappe.db.count(speech.OP)
    assert not frappe.db.count(telephony.CALL, {"medium": "WestCall"})
    return sent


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


def op(index=0):
    return frappe.db.get_value(speech.OP, {"call_log": phone.NAMES[index]},
                               ["status", "estimate", "attempts", "polls", "automatic"], as_dict=True)


def wait_for(check, description, timeout=360):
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


def verify_mail(sent):
    box = frappe.get_doc("Email Account", email.main)
    assert str(box.saures_uid) == "2" and str(box.saures_validity) == "41" and box.saures_last_sync
    inbox = email.inbox()
    assert len(inbox) == 1 and inbox[0]["account"] == email.main
    assert state(sent) == "Sent"
    assert frappe.db.get_value(mail.QUEUE, {"communication": sent}, "status") == "Sent"


def verify_call():
    call = telephony.call_doc(phone.NAMES[0])
    assert call.saures_audio and call.saures_speech_status == "completed"
    assert call.saures_transcript == "Тестовая фраза"
    assert telephony.audio_bytes(call) == phone.wav(0)
    assert op().estimate == 1515 and op().attempts == op().polls == op().automatic == 1
    for key, count in (("audio", 2), ("submit", 1), ("poll", 1), ("result", 1)):
        assert events().count(key) == (0 if RECOVER else count)
    assert frappe.db.count(telephony.CALL, {"medium": "WestCall"}) == 2
    assert frappe.db.count(speech.OP) == 1
    assert telephony.audio_bytes(telephony.call_doc(phone.NAMES[1])) == phone.wav(1)


def run():
    connect()
    assert scheduler.is_scheduler_inactive(verbose=False)
    assert frappe.conf.mute_emails and frappe.conf.disable_scheduler and frappe.conf.pause_scheduler
    assert not telephony.network() and mail_transport.offline_site(SITE, frappe.conf)
    assert not frappe.db.get_single_value("System Settings", "enable_scheduler")
    jobs = frappe.get_all(JOB, fields=["name", "method", "stopped", "cron_format", "create_log", "last_execution"])
    chosen = [row for row in jobs if row.method in METHODS]
    assert len(chosen) == 3 and all(row.cron_format == "*/5 * * * *" for row in chosen)
    if RECOVER:
        assert frappe.db.count(mail.QUEUE, {"status": "Sent"}) == 1 and frappe.db.count(speech.OP) == 1
        assert not frappe.db.count(mail.QUEUE, {"status": ["in", ["Not Sent", "Sending"]]})
        sent = frappe.db.get_value(mail.COMM, {"saures_phase": "Sent"}, "name")
        box = frappe.get_doc("Email Account", frappe.db.get_value(mail.COMM, sent, "email_account"))
        email.main = box.name
        email.TAG = box.email_id.split("@")[0]
        email.SECRET = box.get_password()
        email.person = frappe.db.get_value(email.CP, {"email": "known" + email.TAG + email.DOMAIN}, "name")
        email.messages[2] = email.message("incoming", "known" + email.TAG + email.DOMAIN)
        cfg = telephony.settings()
        phone.TOKEN, phone.KEY = cfg.get_password("token"), cfg.get_password("speech_key")
        calls = frappe.get_all(telephony.CALL, filters={"medium": "WestCall"},
                               fields=["name", "saures_uid", "start_time"], order_by="saures_uid")
        assert len(calls) == 2
        phone.NAMES = [row.name for row in calls]
        phone.IDENTIFIERS = [row.saures_uid for row in calls]
        zone = ZoneInfo(telephony.get_system_timezone())
        phone.TIME = calls[0].start_time.replace(tzinfo=zone).astimezone(phone.timezone.utc).replace(tzinfo=None)
        phone.UPDATED = True
        verify_mail(sent)
        verify_call()
    else:
        sent = setup()
    print("Fixtures ready", flush=True)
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
        with (patch.object(frappe, "init", init), patch.object(scheduler, "get_scheduler_tick", return_value=20),
              patch.object(telephony, "network", lambda: telephony.https is https)):
            launch(scheduler.start_scheduler)
            active = launch(worker)
            wait_for(lambda: state(sent) == "Sent" and op() and op().status == "completed",
                     "scheduled mail, WestCall and SpeechKit", 480)
            connect()
            verify_mail(sent)
            verify_call()
            for row in chosen:
                assert frappe.db.count(LOG, {"scheduled_job_type": row.name, "status": "Complete"})
            print("Complete for all three jobs", flush=True)
            assert events().count("smtp") == (0 if RECOVER else 1)
            broken, pending = queue_message(), queue_message()
            frappe.db.commit()
            event("crash-mail")
            frappe.destroy()
            wait_for(lambda: "smtp-accepted" in events() and state(broken) == "Sending",
                     "SMTP DATA accepted, RQ child killed")
            time.sleep(3)
            stop(active, force=True)
            active = launch(worker)
            wait_for(lambda: state(broken) == "Unknown" and state(pending) == "Sent",
                     "new worker recovered SMTP without replay")
            connect()
            verify_mail(sent)
            verify_call()
            assert events().count("smtp") == (2 if RECOVER else 3)
            assert len(email.delivered) == (2 if RECOVER else 3)
            assert len({msg["Message-ID"] for _, msg in email.delivered}) == len(email.delivered)
            assert frappe.db.get_value(mail.QUEUE, {"communication": broken}, "status") == "Error"
            assert frappe.db.get_value(mail.QUEUE, {"communication": pending}, "status") == "Sent"
            print("SMTP recovery: one unknown, next message sent", flush=True)
            assert speech.request(phone.NAMES[1], 1)["status"] == "queued"
            event("crash-speech")
            frappe.db.commit()
            frappe.destroy()
            wait_for(lambda: "speech-accepted" in events() and op(1).status == "sending",
                     "SpeechKit submit accepted, RQ child killed")
            time.sleep(3)
            stop(active, force=True)
            active = launch(worker)
            wait_for(lambda: op(1).status == "unknown", "SpeechKit unknown after stale sending", 420)
            connect()
            assert op(1).attempts == 1 and op(1).polls == 0 and op(1).estimate == 1515
            assert op().status == "completed" and events().count("submit") == (1 if RECOVER else 2)
            assert speech.detail(telephony.call_doc(phone.NAMES[1]))["usage"]["daily"] == 3030
            assert speech.request(phone.NAMES[1], 1)["status"] == "unknown"
            print("SpeechKit recovery: two reservations, no repeated POST", flush=True)
            after = queue_message()
            frappe.db.commit()
            event("crash-claim")
            frappe.destroy()
            wait_for(lambda: "claim" in events(), "RQ child killed after claim before phase update")
            time.sleep(3)
            stop(active, force=True)
            connect()
            assert state(after) == "Queued"
            assert frappe.db.get_value(mail.QUEUE, {"communication": after}, "status") == "Not Sent"
            frappe.destroy()
            launch(worker)
            wait_for(lambda: state(after) == "Sent", "uncommitted claim rolled back, one SMTP delivery")
            connect()
            assert events().count("smtp") == (3 if RECOVER else 4)
            assert len(email.delivered) == (3 if RECOVER else 4)
            assert len({msg["Message-ID"] for _, msg in email.delivered}) == len(email.delivered)
            assert events().count("submit") == (1 if RECOVER else 2)
            assert state(broken) == "Unknown" and op(1).status == "unknown"
            verify_mail(sent)
            print("PASS final events", events(), flush=True)
            frappe.destroy()
    finally:
        for pid in reversed(WORKERS.copy()):
            stop(pid)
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
    from frappe.email.doctype.email_queue.email_queue import EmailQueue
    claim_original = EmailQueue.claim
    smtp_original = mail_transport._SMTP.data
    with ExitStack() as stack:
        trust = stack.enter_context(email.peers())
        stack.enter_context(trust)
        stack.enter_context(patch.object(EmailQueue, "claim", claim))
        stack.enter_context(patch.object(mail_transport._SMTP, "data", smtp_data))
        stack.enter_context(patch.object(telephony, "https", https))
        stack.enter_context(patch.object(mail_transport, "public_endpoint", side_effect=AssertionError("network")))
        run()
