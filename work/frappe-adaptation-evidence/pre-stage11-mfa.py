"""B01-only transaction. Check the native TOTP verifier and Redis, without changing site-wide settings."""
import sys
from types import SimpleNamespace
from uuid import uuid4

sys.path.insert(0, "/opt/saures")
import ops

conf = ops.site_config()
if not __debug__: raise RuntimeError("Assertions required")
assert ops.SITE == "saures-test.localhost" and conf["saures_local_owner"] == ops.owner()
assert conf["saures_b01"] == conf["saures_catalog_test_mode"] == conf["mute_emails"] == 1
assert conf["saures_messenger_network"] == conf["saures_telephony_network"] == 0
frappe = ops.connect()
from frappe import twofactor as mfa
from frappe.auth import get_login_attempt_tracker
from frappe.utils.password import encrypt
import pyotp


def denied(*args):
    raise frappe.AuthenticationError


prefix = "qa11-" + uuid4().hex[:10]
email = prefix + "@example.test"
manager = SimpleNamespace(user=email, fail=denied)
tracker = get_login_attempt_tracker(email)
try:
    system = frappe.get_single("System Settings")
    print("B01 policy", bool(system.enable_two_factor_auth), system.two_factor_method,
          system.allow_consecutive_login_attempts, system.allow_login_after_fail, system.session_expiry)
    role = frappe.get_doc(doctype="Role", role_name=prefix, two_factor_auth=1, desk_access=1).insert()
    user = frappe.get_doc(doctype="User", email=email, first_name="Synthetic",
                          user_type="System User", roles=[{"role": role.name}], send_welcome_email=0).insert()
    assert mfa.two_factor_is_enabled_for_(user)
    secret = pyotp.random_base32()
    mfa.set_default(email + "_otpsecret", encrypt(secret))
    mfa.set_default(email + "_otplogin", 1)
    assert mfa.get_default(email + "_otplogin")
    assert mfa.process_2fa_for_otp_app(email, secret, "B01") == {"method": "OTP App", "setup": True}
    frappe.local.form_dict = frappe._dict()
    assert mfa.confirm_otp_token(manager) is False
    try:
        mfa.confirm_otp_token(manager, otp="123456", tmp_id=prefix + "-missing")
    except mfa.ExpiredLoginException:
        pass
    else:
        raise AssertionError("Expired challenge accepted")
    # The second factor only. No login, session, email or SMS is created.
    frappe.cache.set_value(prefix + "_otp_secret", secret, expires_in_sec=30)
    totp = pyotp.TOTP(secret)
    invalid = "111111" if totp.now() != "111111" else "222222"
    try:
        mfa.confirm_otp_token(manager, otp=invalid, tmp_id=prefix)
    except frappe.AuthenticationError:
        assert tracker.login_failed_count == 1
    else:
        raise AssertionError("Wrong code accepted")
    assert mfa.confirm_otp_token(manager, otp=totp.now(), tmp_id=prefix)
    assert not tracker.login_failed_count
    print("PASS role, missing/expired/wrong/valid TOTP, tracker increment and reset")
    if system.allow_consecutive_login_attempts and system.allow_login_after_fail:
        limit = int(system.allow_consecutive_login_attempts)
        for _ in range(limit):
            tracker.add_failure_attempt()
        print("Allowed at limit", tracker.is_user_allowed())
        tracker.add_failure_attempt()
        assert not tracker.is_user_allowed()
        print("PASS tracker blocked after", limit + 1)
finally:
    tracker.add_success_attempt()
    frappe.cache.delete_value(prefix + "_otp_secret")
    frappe.db.rollback()
    assert not frappe.db.exists("User", email) and not frappe.db.exists("Role", prefix)
    frappe.destroy()
