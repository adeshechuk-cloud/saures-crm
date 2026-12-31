"""Aggregate B01 role and MFA policy only. No credentials, enrollment or sign-in.

Run with -I -B from the stand's SAURES-CRM-frappe directory. The normal site
connection runs only SELECTs in a read-only transaction. A role flag is not
evidence of enrollment or successful login. No user identifiers leave the backend.
"""
import argparse
import json
from pathlib import Path
import re
import runpy

SETTINGS = """SELECT field, value FROM `tabSingles`
WHERE doctype='System Settings'
AND field IN ('enable_two_factor_auth','two_factor_method')"""
ROLES = """SELECT COUNT(*), COALESCE(SUM(EXISTS(
    SELECT 1 FROM `tabHas Role` h INNER JOIN `tabRole` r ON r.name=h.role
    WHERE h.parenttype='User' AND h.parentfield='roles' AND h.parent=u.name
    AND r.two_factor_auth=1 AND r.disabled=0)),0)
FROM `tabUser` u WHERE u.enabled=1 AND u.user_type='System User'
AND u.name NOT IN ('Administrator','Guest')"""


MANAGER = """SELECT COUNT(*), COALESCE(MAX(two_factor_auth),0)
FROM `tabRole` WHERE name='System Manager' AND disabled=0"""


def probe_source(administrator=False):
    if type(administrator) is not bool:
        raise ValueError("Invalid scope")
    return f"""
import json,sys
sys.path.insert(0, '/opt/saures')
import ops
cfg=ops.site_config()
expected=dict(ops.SAFETY, saures_b01=1, pause_scheduler=0, disable_scheduler=0,
              saures_telephony_network=0, saures_local_owner=ops.owner(), db_host="db")
if ops.SITE!='saures-test.localhost' or any(cfg.get(k)!=v for k,v in expected.items()):
    raise RuntimeError('Unexpected site')
frappe=ops.connect()
try:
    db=frappe.db
    db.sql('START TRANSACTION READ ONLY')
    settings=dict(db.sql({SETTINGS!r}))
    result=[settings.get('enable_two_factor_auth') in ('1', 1),
            settings.get('two_factor_method')=='OTP App']
    if {administrator!r}:
        from frappe import twofactor
        manager, flag=db.sql({MANAGER!r})[0]
        result.extend([bool(twofactor.two_factor_is_enabled_for_('Administrator')),
                       'System Manager' in frappe.get_roles('Administrator'),
                       bool(manager), bool(flag)])
    else:
        n, flagged=db.sql({ROLES!r})[0]
        result.extend([int(n), int(flagged)])
    print(json.dumps(result))
finally:
    frappe.db.rollback()
    frappe.destroy()
"""


def summary(raw, administrator=False):
    data = json.loads(raw)
    if administrator:
        if (type(data) is not list or len(data) != 6 or any(type(v) is not bool for v in data)
                or (data[5] and not data[4])):
            raise ValueError("Invalid built-in policy result")
        return dict(port=18811, global_enabled=data[0], otp_app_configured=data[1],
                    builtin_role_mfa=data[2], builtin_has_system_manager=data[3],
                    system_manager_enabled=data[4], system_manager_mfa=data[5],
                    outbound_email_muted=True, enrollment_checked=False,
                    login_checked=False, status="REVIEW_PENDING")
    if (type(data) is not list or len(data) != 4
            or any(type(v) is not bool for v in data[:2])
            or any(type(v) is not int for v in data[2:])
            or not 0 <= data[3] <= data[2]):
        raise ValueError("Invalid policy result")
    enabled, app, staff, flagged = data
    return dict(port=18811, global_enabled=enabled, otp_app_configured=app,
                outbound_email_muted=True, system_users_except_builtin=staff,
                users_with_mfa_role=flagged, enrollment_checked=False,
                login_checked=False, status="REVIEW_PENDING")


def inspect(image, project, administrator=False):
    if (not re.fullmatch(r"sha256:[0-9a-f]{64}", image)
            or not re.fullmatch(r"saures-frappe-[0-9a-f]{12}", project)):
        raise ValueError("Expected pinned B01")
    lab = runpy.run_path(str(Path(__file__).with_name("e1-migration.py")))
    local = lab["local"]
    with local.operation_lock():
        ids = lab["active_site"](image, project)
        engine = local.Docker()
        output = engine.call("exec", ids["backend"], lab["recovery"]["PYTHON"],
                             "-I", "-B", "-c", probe_source(administrator), timeout=45)
        if ids != lab["active_site"](image, project):
            raise ValueError("Site changed")
    return summary(output, administrator)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--administrator", action="store_true",
                        help="Report only built-in policy and System Manager flags")
    args = parser.parse_args()
    try:
        print(json.dumps(inspect(args.image, args.project, args.administrator)))
    except Exception:
        print(json.dumps({"port": 18811, "status": "UNCONFIRMED"}))
        raise SystemExit(1)
