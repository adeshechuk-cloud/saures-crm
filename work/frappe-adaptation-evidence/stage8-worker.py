"""One isolated RQ job. Use only with the fresh synthetic QA project on 18808."""
import os
from secrets import token_hex
from time import time
from unittest.mock import patch

import frappe
from frappe.utils.background_jobs import get_queue, start_worker
from saures_crm import bots, messenger


def connect():
    frappe.init("saures-test.localhost")
    frappe.connect()
    assert frappe.conf.saures_local_owner == os.environ["SAURES_OWNER"]
    assert frappe.conf.saures_catalog_test_mode == 1 and frappe.conf.disable_scheduler
    assert frappe.conf.mute_emails and not frappe.conf.get("saures_messenger_network")
    frappe.set_user("Administrator")


def synthetic(channel, token, method, params):
    assert channel == "Telegram"
    if method == "getMe":
        result = dict(id=10001, is_bot=True, first_name="Synthetic")
    else:
        assert method == "getUpdates" and params["limit"] == 50
        result = [dict(update_id=10, message=dict(
            message_id=90, date=int(time()), text="Проверка RQ",
            chat=dict(id=112, type="private", first_name="Synthetic"),
            **{"from": dict(id=112, is_bot=False, first_name="Synthetic")}))]
    return dict(ok=True, result=result)


def main():
    os.chdir("sites")
    connect()
    queue = get_queue("short")
    assert not queue.count
    employee = frappe.db.get_value(messenger.ACCOUNT, {"channel": "Telegram"}, "employee")
    name = frappe.db.get_value(messenger.ACCOUNT, {"external_id": "10001", "channel": "Telegram"}, "name")
    if not name:
        name = messenger.save("Test RQ " + token_hex(4), "Telegram", employee, "10001:" + token_hex(20))
    with patch.object(bots, "exchange", synthetic):
        assert messenger.check(name)["verified"]
        messenger.toggle(name, 1)
        frappe.db.commit()
        for attempt in range(2):
            job = frappe.enqueue("saures_crm.messenger.sync", queue="short", name=name)
            assert queue.get_job_ids() == [job.id]
            frappe.destroy()
            start_worker(queue="short", burst=True, quiet=True)
            connect()
            assert job.is_finished and not queue.count
            assert frappe.db.count(messenger.MESSAGE, {"account": name}) == 1
            assert frappe.db.get_value(messenger.ACCOUNT, name, "cursor") == "11"
            print("Worker", attempt + 1, "OK", flush=True)
        messenger.toggle(name, 0)
        messenger.forget(name)
        frappe.db.commit()
    frappe.destroy()


if __name__ == "__main__":
    main()
