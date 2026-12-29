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

# Importing the full Framework in a concurrent health check can exceed the
# sampling interval. Only read the clock setting and oldest outbound stamp.
TABLE = "Saures Messenger Message"
STATE = "Отправляется"


def oldest(query):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    rows = query("SELECT stamp FROM `tabSaures Messenger Message` "
                 "WHERE direction='out' AND status=%s ORDER BY stamp LIMIT 1", (STATE,))
    if not rows:
        return 0
    stamp = rows[0][0]
    if not isinstance(stamp, datetime):
        raise ValueError("Invalid pending timestamp")
    settings = query("SELECT value FROM `tabSingles` WHERE doctype='System Settings' AND field='time_zone'", ())
    # Match frappe.utils.data.get_system_timezone and now_datetime.
    zone = (settings[0][0] if settings else None) or "Asia/Kolkata"
    age = (datetime.now(ZoneInfo(zone)).replace(tzinfo=None) - stamp).total_seconds()
    if age < 0:
        raise ValueError("Future pending message timestamp")
    return int(age)


def read_only():
    import pymysql

    if cfg.get("db_type") != "mariadb" or cfg.get("db_user") != cfg["db_name"]:
        raise ValueError("Unexpected site DB account")
    with pymysql.connect(host="db", port=3306, database=cfg["db_name"], user=cfg["db_user"],
                         password=cfg["db_password"], connect_timeout=5, read_timeout=6,
                         write_timeout=5, charset="utf8mb4") as db, db.cursor() as cursor:
        cursor.execute("START TRANSACTION READ ONLY")
        def query(sql, args):
            cursor.execute(sql, args)
            return cursor.fetchall()
        return oldest(query)


if not sys.argv[1:]:
    try:
        print(read_only())
    except Exception as exc:
        raise SystemExit("Outbox read failed: " + type(exc).__name__) from None
    raise SystemExit(0)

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
    assert (TABLE, STATE) == (MESSAGE, PENDING)
    if sys.argv[1:] in (["--drill"], ["--compare"]):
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
            assert abs(initial - oldest(frappe.db.sql)) <= 1
            if sys.argv[1:] == ["--compare"]:
                # Synthetic older row only in this transaction, to cross the alarm threshold immediately.
                frappe.db.sql("UPDATE `tabSaures Messenger Message` SET stamp=stamp - INTERVAL 310 SECOND WHERE name=%s", (name,))
            else:
                sleep(305)
            delayed = measure()
            elapsed = round(monotonic() - started, 3)
            assert abs(delayed - oldest(frappe.db.sql)) <= 1
            assert delayed > 300
            if sys.argv[1:] == ["--drill"]:
                assert elapsed >= 305
        finally:
            frappe.db.rollback()
        assert not frappe.db.exists(MESSAGE, name) and measure() == 0
        assert read_only() == 0
        if sys.argv[1:] == ["--compare"]:
            print("PASS synthetic timestamps agree with Framework at initial, delayed and rollback states")
            raise SystemExit(0)
        print(json.dumps(dict(initial_s=initial, delayed_s=delayed, elapsed_s=elapsed, after_rollback_s=0, transport_enabled=False)))
    else:
        raise ValueError("Unknown probe")
finally:
    frappe.db.rollback()
    frappe.destroy()
