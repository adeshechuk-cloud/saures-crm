"""Run with env/bin/python on a fresh isolated synthetic site only."""
import os
from secrets import token_hex
from unittest.mock import patch

import frappe
from crm.api import accept_invitation, invite_by_email
from crm.api.user import add_existing_users


def create(email, user_type):
    return frappe.get_doc(doctype="User", email=email, first_name="Synthetic",
                          user_type=user_type, send_welcome_email=0).insert()


def check():
    tag = token_hex(5)
    direct, invitee, website, denied = [
        f"{name}-{tag}@example.test" for name in ("staff", "invite", "site", "denied")
    ]
    roles = {"System Manager", "Sales Manager", "Sales User"}
    frappe.set_user("Administrator")
    create(direct, "System User")
    assert roles <= set(frappe.get_roles(direct))
    print("Desk: administrator roles assigned")
    create(website, "Website User")
    assert "System Manager" not in frappe.get_roles(website)
    print("Website: no administrator role")
    with patch("frappe.sendmail"):
        existing = frappe.get_doc(doctype="CRM Invitation", email=website, role="Sales User").insert()
        assert existing.role == "Sales User"
        print("Existing account: requested invitation role preserved")
        invite_by_email(invitee, "Sales User")
        invitation = frappe.get_doc("CRM Invitation", {"email": invitee})
        assert invitation.role == "System Manager"
        frappe.set_user("Guest")
        accept_invitation(invitation.key)
        assert roles <= set(frappe.get_roles(invitee))
        print("CRM invitation: administrator roles assigned on acceptance")
        frappe.set_user("Administrator")
        user = frappe.get_doc("User", direct)
        user.remove_roles("System Manager")
        user.reload().save()
        assert "System Manager" not in frappe.get_roles(direct)
        print("Update: manual demotion preserved")
        frappe.set_user(direct)
        try:
            invite_by_email(denied, "Sales User")
        except frappe.PermissionError:
            assert not frappe.db.exists("CRM Invitation", {"email": denied})
            print("Sales Manager: administrator invitation denied")
        else:
            raise AssertionError("Unexpected permission to invite an administrator")
        try:
            add_existing_users([website], "System Manager")
        except frappe.PermissionError:
            print("Sales Manager: adding an administrator denied")
        else:
            raise AssertionError("Unexpected permission to add an administrator")
    frappe.set_user("Administrator")
    add_existing_users([website], "System Manager")
    assert roles <= set(frappe.get_roles(website))
    print("Existing account: administrator roles assigned when joining CRM")
    profile = frappe.get_doc(doctype="Role Profile", role_profile=tag,
                             roles=[{"role": "Sales User"}]).insert()
    user = frappe.get_doc(doctype="User", email=denied, first_name="Synthetic",
                          user_type="System User", send_welcome_email=0,
                          role_profiles=[{"role_profile": profile.name}])
    try:
        user.insert()
    except frappe.ValidationError as exc:
        assert "System Manager" in str(exc)
        assert not frappe.db.exists("User", denied)
        print("Role profile: incompatible profile rejected")
    else:
        raise AssertionError("Incompatible profile accepted")


if __name__ == "__main__":
    frappe.init("saures-test.localhost", sites_path="sites")
    frappe.connect()
    assert frappe.conf.saures_local_owner == os.environ["SAURES_OWNER"]
    assert frappe.conf.saures_catalog_test_mode == 1 and frappe.conf.mute_emails
    try:
        check()
    finally:
        frappe.db.rollback()
        frappe.destroy()
