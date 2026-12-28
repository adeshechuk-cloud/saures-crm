"""One timed delivery from the independent simulator process during the UI test."""
import os
import time
import frappe
from personal_sim import OfflineClient, cycle, personal

os.chdir("sites")
deadline = time.monotonic() + 360
while time.monotonic() < deadline:
    frappe.init("saures-test.localhost")
    frappe.connect()
    frappe.set_user("Administrator")
    try:
        assert personal._worker_allowed()
        first = next(iter(OfflineClient.profiles))
        account = next((row for row in personal.m.accounts() if row["channel"] == personal.CHANNEL
                        and row["title"] == first and row["enabled"]), None)
        if account and "81" in personal.watched(account):
            OfflineClient.inject(account["name"], "81", ["txt"])
            print("Injected one synthetic TXT after opt-in", flush=True)
            break
    finally:
        frappe.destroy()
    time.sleep(3)
else:
    raise RuntimeError("No explicit opt-in")
for _ in range(2):
    time.sleep(5)
    cycle()
    print("PASS automatic RQ cycle", flush=True)
