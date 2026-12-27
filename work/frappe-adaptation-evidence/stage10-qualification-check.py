"""Run via stdin in the isolated qualification backend. No provider requests."""
import os
from unittest.mock import patch

import frappe
from saures_crm import bots, mail_accounts, mail_transport, messenger, speech, telephony
from saures_crm.counterparty import api, install
from saures_crm.catalog_import import api as catalog


def denied(fn, error=frappe.PermissionError):
    try:
        fn()
    except error:
        return
    raise AssertionError("Unexpected permission")


def check():
    assert os.environ["SAURES_SITE"] == install.QUALIFICATION_SITE
    frappe.init(install.QUALIFICATION_SITE, sites_path="sites")
    frappe.connect()
    assert install.is_qualification()
    assert not frappe.db.get_single_value("System Settings", "enable_scheduler")
    assert not any(frappe.conf.get(key) for key in ("saures_telephony_network", "saures_messenger_network",
                                                    "saures_messenger_scheduler"))
    frappe.set_user("Administrator")
    assert api.site_gate(True) == "Administrator"
    assert not mail_accounts.list_accounts() and not messenger.accounts()
    config = telephony.config()
    assert not any(config.get(key) for key in ("has_token", "has_key", "west_enabled", "speech_enabled", "auto"))
    for kind in ("Email Queue", messenger.MESSAGE, messenger.DIALOG, speech.OP, telephony.CALL):
        assert not frappe.db.count(kind)
    denied(catalog._gate)
    print("PASS empty site, admin, scheduler, catalog")
    with patch.dict(frappe.conf, {"saures_telephony_network": 1, "saures_messenger_network": 1}), \
            patch.object(mail_transport, "public_endpoint") as dns:
        denied(lambda: mail_transport.endpoint("imap.example.invalid", 993), mail_transport.MailError)
        denied(bots._network, bots.Failure)
        assert not telephony.network() and not speech._network()
        dns.assert_not_called()
    print("PASS transport blocked before DNS even with network flags")
    for key in ("saures_local_owner", "saures_qualification", "mute_emails", "pause_scheduler", "disable_scheduler"):
        with patch.dict(frappe.conf, {key: None}):
            denied(api.site_gate)
            denied(api.guard_qualification_request)
    with patch.dict(frappe.conf, {"saures_catalog_test_mode": 1}):
        denied(api.site_gate)
    for user in ("Guest", "other@example.invalid"):
        with patch.object(frappe.session, "user", user):
            denied(api.site_gate)
            denied(mail_accounts.list_accounts)
            if user != "Guest":
                denied(api.guard_qualification_request)
    assert "saures_crm.counterparty.api.guard_qualification_request" in frappe.get_hooks("auth_hooks")
    print("PASS owner, profile, user and request guard")
    frappe.db.rollback()
    frappe.destroy()


if __name__ == "__main__":
    check()
