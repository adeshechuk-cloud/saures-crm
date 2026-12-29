"""B01-only age of the oldest pending outgoing message in Frappe site time."""
from time import monotonic, sleep
import json
from secrets import token_hex
import sys

sys.path.insert(0, "/opt/saures")
import ops

cfg = ops.site_config()
if not (__debug__ and cfg.get("saures_b01") == cfg.get("mute_emails") == cfg.get("saures_catalog_test_mode") == 1
        and cfg.get("saures_messenger_network") == cfg.get("saures_telephony_network") == 0
        and cfg.get("saures_messenger_scheduler") == 0 and cfg.get("db_host") == "db"
        and str(cfg.get("db_port")) == "3306" and cfg.get("db_name") == "saures_test_" + ops.owner()[:12]
        and ops.SITE == "saures-test.localhost" and cfg["saures_local_owner"] == ops.owner()):
    raise RuntimeError("Not a synthetic B01")
frappe = ops.connect()
from frappe.utils import get_datetime, now_datetime
from saures_crm.messenger import MESSAGE, PENDING


def measure():
    # Same direction, status, stamp and clock as process_sync. Never return message contents.
    rows = frappe.get_all(MESSAGE, filters={"direction": "out", "status": PENDING},
                          fields=["stamp"], order_by="stamp asc", limit=1)
    if not rows:
        return 0
    if not rows[0].stamp:
        raise ValueError("Missing pending message timestamp")
    age = (now_datetime() - get_datetime(rows[0].stamp)).total_seconds()
    if age < 0:
        raise ValueError("Future pending message timestamp")
    return int(age)


try:
    if sys.argv[1:] == ["--drill"]:
        name = "b01-obs-" + token_hex(12)
        # InnoDB, no hooks, no queue, no commit. An independent transaction cannot dispatch the row.
        assert frappe.db.sql("SELECT ENGINE FROM information_schema.tables WHERE table_schema=DATABASE() "
                             "AND table_name='tabSaures Messenger Message'")[0][0] == "InnoDB"
        assert not frappe.db.sql("SELECT @@autocommit")[0][0]
        assert not frappe.db.exists(MESSAGE, {"direction": "out", "status": PENDING})
        try:
            started = monotonic()
            frappe.db.sql("INSERT INTO `tabSaures Messenger Message` (name, direction, status, stamp) "
                          "VALUES (%s,'out',%s,%s)", (name, PENDING, now_datetime()))
            initial = measure()
            assert 0 <= initial < 10
            sleep(305)
            delayed = measure()
            elapsed = round(monotonic() - started, 3)
            assert delayed > 300 and elapsed >= 305
        finally:
            frappe.db.rollback()
        assert not frappe.db.exists(MESSAGE, name) and measure() == 0
        print(json.dumps(dict(initial_s=initial, delayed_s=delayed, elapsed_s=elapsed, after_rollback_s=0, transport_enabled=False)))
    elif not sys.argv[1:]:
        print(measure())
    else:
        raise ValueError("Unknown probe")
finally:
    frappe.db.rollback()
    frappe.destroy()
