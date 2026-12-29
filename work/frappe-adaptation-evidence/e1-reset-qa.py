"""Check native reset-link rotation and expiry in a rollback-only synthetic B01 transaction."""
from datetime import timedelta
from secrets import token_urlsafe, token_hex
import sys
from urllib.parse import urlsplit, parse_qs

sys.path.insert(0, "/opt/saures")
import ops

cfg = ops.site_config()
if not (__debug__ and ops.SITE == "saures-test.localhost" and cfg.get("saures_b01") == 1
        and cfg.get("saures_local_owner") == ops.owner() and cfg.get("mute_emails") == 1
        and cfg.get("saures_catalog_test_mode") == 1 and cfg.get("saures_messenger_network") == 0):
    raise RuntimeError("Require synthetic B01")
frappe = ops.connect()
from frappe.core.doctype.user import user as users
from frappe.utils import now_datetime
from frappe.sessions import get_expiry_in_seconds

email = "b01-reset-" + token_hex(7) + "@example.test"


def issue():
    link = person._reset_password(send_email=False)
    (key,) = parse_qs(urlsplit(link).query)["key"]
    assert key and person.reset_password_key == users.sha256_hash(key) != key
    valid = users._get_user_for_update_password(key, None)
    assert valid.user == email and not valid.get("message")
    return key


def rejected(key):
    before = frappe.db.sql("select count(*) from __Auth where doctype='User' and name=%s", email)
    frappe.local.response = frappe._dict()
    message = users.update_password(new_password=token_urlsafe(32), key=key)
    assert message and frappe.local.response.http_status_code == 410
    assert not before[0][0] and before == frappe.db.sql(
        "select count(*) from __Auth where doctype='User' and name=%s", email)


try:
    ttl = int(frappe.get_system_settings("reset_password_link_expiry_duration") or 0)
    print("Native TTL seconds, password reset and session", ttl, get_expiry_in_seconds())
    assert ttl > 0
    person = frappe.get_doc(doctype="User", email=email, first_name="Synthetic", user_type="Website User",
                            send_welcome_email=0).insert()
    first = issue()
    replacement = issue()
    assert first != replacement
    rejected(first)
    assert not users._get_user_for_update_password(replacement, None).get("message")
    person.db_set("last_reset_password_key_generated_on", now_datetime()-timedelta(seconds=ttl+5))
    rejected(replacement)
    print("Native link rotation, stale link and expired link: HTTP status 410 in handler, no password stored")
finally:
    frappe.db.rollback()
    assert not frappe.db.exists("User", email)
    frappe.destroy()
