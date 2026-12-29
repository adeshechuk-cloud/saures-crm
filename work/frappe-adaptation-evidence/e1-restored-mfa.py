"""Native OTP App login and logout on the disposable B01 recovery target only."""
import base64
import http.client
from http.cookies import SimpleCookie
import json
import re
import secrets
import ssl
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path("infra").resolve()))
import b01
import local


def require(ok, why):
    if not ok:
        raise ValueError(why)


image, generation = sys.argv[1:]
require(re.fullmatch("sha256:[0-9a-f]{64}", image) and re.fullmatch("restore-[0-9a-f]{10}", generation), "Target")
source = local.STATE/("b01-" + image[7:19])
target = local.checked(source/generation)
parent = local.read_json(source/"owner.json")
record = local.read_json(target/"owner.json")
require(parent["kind"] == record["kind"] == "b01" and parent["image_id"] == record["image_id"] == image
        and parent["project"] != record["project"] and (target/"admin").is_file()
        and not (target/"qa-finished").exists(), "Not in a recovery test")
local.stopped(b01.Docker(source), parent)
engine = b01.Docker(target)
backend = record["project"]+"-backend-1"
require(engine.call("inspect", "-f", "{{.Image}}", backend).strip() == image, "Image")
require(engine.call("port", record["project"]+"-frontend-1", "8080").strip() == "127.0.0.1:18811", "Port")
ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
ctx.load_verify_locations(cafile=str(target/"server.crt"))
email = "test-mfa-" + secrets.token_hex(6) + "@example.test"
password = secrets.token_urlsafe(36)
seed = base64.b32encode(secrets.token_bytes(20)).decode()
fixture = """
import sys
sys.path.insert(0, '/opt/saures')
import ops
cfg = ops.site_config()
assert cfg['saures_b01'] == cfg['mute_emails'] == 1 and cfg['saures_local_owner'] == ops.owner()
assert cfg["saures_messenger_network"] == cfg["saures_telephony_network"] == 0
frappe = ops.connect()
from frappe import twofactor
from frappe.utils.password import encrypt, update_password
"""
setup = """
role = frappe.get_doc(doctype="Role", role_name=email.split('@')[0], two_factor_auth=1, desk_access=0).insert()
user = frappe.get_doc(doctype="User", email=email, first_name="Synthetic", user_type="Website User",
                      roles=[{"role":role.name}], send_welcome_email=0).insert()
update_password(email, password)
assert twofactor.get_verification_method() == "OTP App"
twofactor.set_default(email+"_otpsecret", encrypt(seed))
twofactor.set_default(email+"_otplogin", 1)
assert twofactor.two_factor_is_enabled_for_(user)
frappe.db.set_single_value("System Settings", "enable_two_factor_auth", 1)
frappe.db.commit()
frappe.clear_cache()
assert twofactor.should_run_2fa(email)
"""
cleanup = """
if frappe.db.exists("User", email):
    frappe.db.set_value("User", email, "enabled", 0)
    from frappe.sessions import clear_sessions
    clear_sessions(user=email, force=True)
    frappe.db.commit()
    frappe.clear_cache(user=email)
"""


def run(script):
    # No credentials on the command line, no response bodies in reports.
    params = f"email={email!r}\npassword={password!r}\nseed={seed!r}\n"
    engine.call("exec", "-i", "-w", "/home/frappe/frappe-bench", backend, "env/bin/python", "-B", "-",
                payload=(params+fixture+script).encode(), timeout=120)


def request(path, fields=None, sid=None):
    conn = http.client.HTTPSConnection("127.0.0.1", 18811, context=ctx, timeout=50)
    try:
        headers = {"Content-Type":"application/x-www-form-urlencoded"}
        if sid:
            headers["Cookie"] = "sid=" + sid
        conn.request("POST" if fields is not None else "GET", "/api/method/"+path, urlencode(fields or {}), headers)
        response = conn.getresponse()
        cookies = SimpleCookie()
        for key, value in response.getheaders():
            if key.lower() == "set-cookie":
                cookies.load(value)
        return response.status, json.loads(response.read() or b"{}"), cookies["sid"].value if "sid" in cookies else None
    finally:
        conn.close()


try:
    run(setup)
    status, result, sid = request("login", dict(usr=email, pwd=password))
    require(status == 200 and result["verification"]["method"] == "OTP App"
            and result["verification"]["setup"] and result["tmp_id"], "Challenge")
    require(request("frappe.auth.get_logged_user", sid=sid)[0] in (401, 403), "Authenticated before OTP")
    print("Password only: OTP App challenge without authenticated session", flush=True)
    # Use the same pyotp distribution as the site.
    if time.time() % 30 > 20:
        time.sleep(31 - time.time() % 30)
    code = engine.call("exec", "-i", "-w", "/home/frappe/frappe-bench", backend, "env/bin/python",
                       "-B", "-c", "import sys,pyotp; print(pyotp.TOTP(sys.stdin.read()).now())",
                       payload=seed.encode()).strip()
    status, body, sid = request("login", dict(tmp_id=result["tmp_id"], otp=code))
    require(status == 200 and sid and sid != "Guest", "OTP login")
    status, identity, _ = request("frappe.auth.get_logged_user", sid=sid)
    require(status == 200 and identity.get("message") == email, "Identity")
    print("Native TOTP login and session identity OK", flush=True)
    logout_status = request("logout", {}, sid=sid)[0]
    require(logout_status == 200, f"Logout {logout_status}")
    require(request("frappe.auth.get_logged_user", sid=sid)[0] in (401, 403), "Session still active")
    status, _, _ = request("logout", {}, sid=sid)
    require(status in (200, 401, 403), "Repeat logout")
    again = request("frappe.auth.get_logged_user", sid=sid)[0]
    require(again in (401, 403), "Inconsistent logout")
    print("Logout invalidated session, repeat logout", status, "subsequent identity", again, flush=True)
finally:
    run(cleanup)
