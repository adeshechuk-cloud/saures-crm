"""Use only in the isolated headless synthetic project with a clean database."""
from contextlib import suppress
import json
import os
from pathlib import Path
import secrets
import signal
import time
from unittest.mock import patch

import frappe
from frappe.utils import scheduler
from frappe.utils.background_jobs import get_job, start_worker
from saures_crm import bots, messenger

SITE = "saures-test.localhost"
JOB = "Scheduled Job Type"
LOG = "Scheduled Job Log"


def connect():
    frappe.init(SITE)
    frappe.connect()
    assert frappe.conf.saures_local_owner == os.environ["SAURES_OWNER"]
    assert frappe.conf.saures_catalog_test_mode == 1 and frappe.conf.mute_emails
    assert not any(frappe.conf.get(k) for k in ("saures_telephony_network", "saures_messenger_network"))
    frappe.set_user("Administrator")


def exchange(channel, token, method, params):
    tg = channel == "Telegram"
    if method in ("getMe", "/me"):
        data = dict(is_bot=True, first_name="Synthetic")
        data["id" if tg else "user_id"] = int(token.split(":")[0])
    elif method == "getUpdates":
        assert params.get("offset") in (None, 11)
        event = dict(message_id=90, date=int(time.time()), text="Synthetic",
                     chat=dict(id=112, type="private", first_name="Synthetic"),
                     **{"from": dict(id=112, is_bot=False, first_name="Synthetic")})
        data = [dict(update_id=10, message=event)]
    else:
        assert method == "/updates" and params.get("marker") in (None, 25)
        event = dict(recipient=dict(chat_type="dialog", chat_id=112),
                     sender=dict(user_id=112, is_bot=False, first_name="Synthetic"),
                     timestamp=int(time.time()) * 1000, body=dict(mid="mid.1", seq=1, text="Synthetic"))
        data = dict(marker=25, updates=[dict(update_type="message_created", message=event)])
    return dict(ok=True, result=data) if tg else data


def launch(fn):
    pid = os.fork()
    if not pid:
        try:
            fn()
        finally:
            os._exit(1)
    return pid


def stop(pid):
    with suppress(ProcessLookupError):
        os.kill(pid, signal.SIGTERM)
    with suppress(ChildProcessError):
        os.waitpid(pid, 0)


def main():
    os.chdir("sites")
    connect()
    assert frappe.conf.disable_scheduler and frappe.conf.pause_scheduler
    assert not frappe.db.count(messenger.ACCOUNT) and not frappe.db.count("Email Queue")
    assert not frappe.db.get_single_value("System Settings", "enable_scheduler")
    assert messenger.SYNC_QUEUE in frappe.conf.workers
    jobs = frappe.get_all(JOB, fields=["name", "stopped", "cron_format", "create_log", "method"])
    job = next(row for row in jobs if row.method == "saures_crm.messenger.tick")
    assert job.cron_format == "*/5 * * * *"
    user = "scheduler@example.test"
    frappe.get_doc(dict(doctype="User", email=user, first_name="Synthetic", user_type="System User",
                        send_welcome_email=0, roles=[dict(role="Sales User")])).insert()
    accounts = []
    for number, channel in enumerate(("Telegram", "MAX"), 10001):
        name = messenger.save(channel, channel, user, str(number) + ":" + secrets.token_hex(20))
        assert messenger.check(name)["verified"]
        messenger.toggle(name, 1)
        accounts.append(name)
    site = Path(SITE) / "site_config.json"
    common = Path("common_site_config.json")
    original = {p: p.read_bytes() for p in (site, common)}
    pids = []
    try:
        for row in jobs:
            frappe.db.set_value(JOB, row.name, "stopped", int(row.name != job.name))
        frappe.db.set_value(JOB, job.name, {"cron_format": "* * * * *", "create_log": 1})
        scheduler.enable_scheduler()
        frappe.clear_cache()
        frappe.db.commit()
        for path, flags in ((site, dict(disable_scheduler=0, pause_scheduler=0, saures_messenger_scheduler=1)),
                            (common, dict(scheduler_tick_interval=5))):
            path.write_text(json.dumps({**json.loads(original[path]), **flags}))
        frappe.destroy()
        start = time.monotonic()
        pids.append(launch(scheduler.start_scheduler))
        pids.append(launch(lambda: start_worker(queue="default", quiet=True)))
        worker = lambda: start_worker(queue=messenger.SYNC_QUEUE, quiet=True)
        pids.append(launch(worker))
        completed = 0
        last_end = None
        while time.monotonic() - start < 300 and completed < 3:
            time.sleep(5)
            connect()
            states = frappe.get_all(LOG, filters={"scheduled_job_type": job.name}, pluck="status")
            assert "Failed" not in states
            sync = get_job("saures-messenger-sync")
            if sync and sync.is_failed:
                raise AssertionError("Messenger queue failed")
            if sync and sync.is_finished and sync.ended_at != last_end:
                last_end = sync.ended_at
                completed += 1
                for name, cursor in zip(accounts, ("11", "25")):
                    row = messenger._account(name)
                    assert row.synced and not row.error and str(row.cursor) == cursor
                    assert frappe.db.count(messenger.MESSAGE, {"account": name}) == 1
                print("Scheduled poll", completed, "2 accounts, 2 messages, cursors OK", flush=True)
                if completed == 1:
                    frappe.destroy()
                    stop(pids.pop())
                    pids.append(launch(worker))
            frappe.destroy()
        assert completed >= 3
        print("PASS scheduler, worker restart, elapsed seconds", round(time.monotonic() - start))
    finally:
        for pid in reversed(pids):
            stop(pid)
        for path, raw in original.items():
            path.write_bytes(raw)
        frappe.destroy()
        connect()
        scheduler.disable_scheduler()
        for row in jobs:
            frappe.db.set_value(JOB, row.name, "stopped", row.stopped)
        frappe.db.set_value(JOB, job.name, {"cron_format": job.cron_format, "create_log": job.create_log})
        frappe.clear_cache()
        frappe.db.commit()
        assert scheduler.is_scheduler_inactive()
        frappe.destroy()


if __name__ == "__main__":
    with patch.object(bots, "exchange", exchange):
        main()
