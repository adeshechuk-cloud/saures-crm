"""Run on a synthetic B01 backend only. No HTTP login or external providers."""
from datetime import datetime, timezone
from secrets import token_hex, token_urlsafe
from types import SimpleNamespace
import sys
from unittest.mock import patch
from zoneinfo import ZoneInfo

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
from frappe.core.doctype.user import user as users
from frappe.utils import password
from saures_crm import mail, messenger_files, telephony
from saures_crm.catalog_import import parser


def rejected(exc, fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except exc:
        return
    raise AssertionError("Refusal expected")


def password_check():
    # Bind the native verifier to this synthetic user only. Avoid the HTTP
    # login manager's commit of an authentication log from this transaction.
    user = "b01-account-" + token_hex(6) + "@example.test"
    before = frappe.session.user
    auth = getattr(frappe.local, "login_manager", None)
    try:
        frappe.get_doc(doctype="User", user_type="Website User", email=user,
                       first_name="Synthetic", send_welcome_email=0).insert()
        current = token_urlsafe(32)
        password.update_password(user, current)
        frappe.set_user(user)
        frappe.local.login_manager = SimpleNamespace(check_password=password.check_password)
        with patch.object(users, "_update_password", side_effect=AssertionError("Unexpected write")) as update:
            rejected(frappe.AuthenticationError, users.update_password,
                     new_password=token_urlsafe(32), old_password=token_urlsafe(32))
            update.assert_not_called()
        assert password.check_password(user, current) == user
    finally:
        frappe.db.rollback()
        frappe.set_user(before)
        frappe.local.login_manager = auth
    assert not frappe.db.exists("User", user) and not password.has_password(user)
    print("FR-03-10 handler rejected incorrect current value, no write, original verified, user rolled back")


def file_limits():
    size = mail.MAX_FILES
    mail.validate_attachment("a.txt", b"x", size-1)
    rejected(frappe.ValidationError, mail.validate_attachment, "a.txt", b"x", size)
    m = messenger_files.bots.MAX_FILE
    raw = b"a"*m
    assert messenger_files.validate("a.txt", raw)[1] == raw
    rejected(frappe.ValidationError, messenger_files.validate, "a.txt", raw+b"x")
    rejected(parser.CatalogValidationError, parser.parse_catalog, b"a"*(parser.MAX_BYTES+1), parser.XML_SOURCE)
    print("NFR-09 local byte caps, mail total / messenger / catalog", size, m, parser.MAX_BYTES)
    print("At cap accepted for mail and messenger TXT. Cap plus one rejected on all three paths.")


def display_time():
    utc = datetime(2026, 1, 31, 23, 30)
    with patch.object(telephony, "get_system_timezone", return_value="Europe/Moscow"):
        local = telephony.site_time(utc)
    assert local == datetime(2026, 2, 1, 2, 30)
    assert local.replace(tzinfo=ZoneInfo("Europe/Moscow")).astimezone(timezone.utc).replace(tzinfo=None) == utc
    with patch.object(telephony, "get_system_timezone", return_value="UTC"):
        assert telephony.site_time(utc) == utc
    print("FR-31-07 UTC to Moscow crossed date boundary and round-tripped with original zone")
    print("No site timezone change or historical data migration exercised")


try:
    password_check()
    file_limits()
    display_time()
finally:
    frappe.db.rollback()
    frappe.destroy()
