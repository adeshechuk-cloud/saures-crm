"""Run after e1-migration-site.py and e1-b01-read-latency.py on a stopped, migrated fixture copy only.

Exercise native role policy and transactional card APIs. This is not a login,
an MFA enrollment or a multi-user benchmark. No passwords, sessions or OTPs.
"""
from contextlib import redirect_stdout, redirect_stderr
import json
import os
from time import perf_counter_ns
from uuid import uuid4


def role_policy(frappe, tag):
    from frappe import twofactor
    prefix = "qa11-" + uuid4().hex[:12]
    email = prefix + "@example.test"
    staff = frappe.get_doc("User", tag + "-staff@example.test")
    visitor = frappe.get_doc("User", tag + "-visitor@example.test")
    roles = set(frappe.get_roles(staff.name))
    require({"System Manager", "Sales Manager", "Sales User"} <= roles
            and "System Manager" not in frappe.get_roles(visitor.name), "Role assignment drift")
    require(not frappe.db.exists("User", email) and not frappe.db.exists("Role", prefix),
            "Fixture collision")
    settings = frappe.get_single("System Settings")
    try:
        role = frappe.get_doc(doctype="Role", role_name=prefix, two_factor_auth=1, desk_access=1).insert()
        user = frappe.get_doc(doctype="User", email=email, first_name="Synthetic",
                              user_type="System User", roles=[{"role": role.name}], send_welcome_email=0).insert()
        require(bool(twofactor.two_factor_is_enabled_for_(user)), "Native role policy not applied")
        result = dict(role_applied=True, roles_match=True, policy_enabled=bool(settings.enable_two_factor_auth),
                      otp_app=twofactor.get_verification_method() == "OTP App",
                      staff_role_mfa=bool(twofactor.two_factor_is_enabled_for_(staff)))
    finally:
        frappe.db.rollback()
    require(not frappe.db.exists("User", email) and not frappe.db.exists("Role", prefix),
            "Role fixture persisted")
    return result


def edit_cards(frappe, tag):
    from saures_crm.counterparty import api
    staff = tag + "-staff@example.test"
    frappe.set_user(staff)
    require(api.site_gate(write=True) == staff, "Unexpected staff identity")
    api.check_staff(staff)
    samples = {k: [] for k in ("create", "retry", "edit", "search")}

    def timed(label, call, *args, **kwargs):
        start = perf_counter_ns()
        value = call(*args, **kwargs)
        samples[label].append(perf_counter_ns() - start)
        return value

    for _ in range(25):
        key = str(uuid4())
        label = "qa11-" + key[:12]
        data = dict(kind="Организация", display_name=label, legal_name=label,
                    inn="", kpp="", ogrn="", city="", phone="", email="")
        try:
            created = timed("create", api.create_counterparty, data, request_id=key)
            retry = timed("retry", api.create_counterparty, data, request_id=key)
            name = created["name"]
            require(retry["name"] == name and frappe.db.count(api.CP, {"display_name": label}) == 1,
                    "Duplicate after retry")
            organization = created["native_organization"]
            receipt = frappe.db.get_value(api.CREATION_RECEIPT, {"request_id": key, "target_name": name,
                                                                  "target_doctype": api.CP}, "name")
            require(receipt == key and organization
                    and frappe.db.get_value("CRM Organization", organization, "organization_name") == label,
                    "Missing linked record")
            updated = timed("edit", api.update_counterparty, name, created["modified"],
                            dict(data, display_name=label + "-edited"))
            rows = timed("search", api.list_counterparties, q=label, page=1)["rows"]
            require(len(rows) == 1 and rows[0]["name"] == name and updated["name"] == name
                    and rows[0]["display_name"] == label + "-edited"
                    and api.get_counterparty(name)["counterparty"]["display_name"] == label + "-edited",
                    "Unexpected card after edit")
        finally:
            frappe.db.rollback()
        require(not frappe.db.exists(api.CP, name) and not frappe.db.exists(api.CREATION_RECEIPT, receipt)
                and not frappe.db.exists("CRM Organization", organization),
                "Transaction persisted")
    return {op: summary(values, 25) for op, values in samples.items()}


def workflow():
    with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
        ops, tag = checked_site(True)
        frappe = ops.connect()
        try:
            ops.require_no_gateway(frappe)
            require(not frappe.db.sql("SELECT @@autocommit")[0][0], "Autocommit is enabled")
            policy = role_policy(frappe, tag)
            samples = edit_cards(frappe, tag)
        finally:
            try:
                frappe.db.rollback()
            finally:
                frappe.destroy()
    print(json.dumps(dict(role_policy=policy, timings=samples, rolled_back=True, full_nfr=False)))
