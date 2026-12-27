"""Verify synthetic communication data without printing sensitive values."""
from hashlib import sha256
import json
import os
from pathlib import Path

import frappe
from saures_crm import messenger, messenger_files, speech, telephony


def digest(value):
    return sha256(value).hexdigest()


def snapshot():
    frappe.init("saures-test.localhost", sites_path="sites")
    frappe.connect()
    assert frappe.conf.saures_catalog_test_mode == 1
    assert frappe.conf.saures_local_owner == os.environ["SAURES_OWNER"]
    assert all(frappe.conf.get(flag) for flag in ("mute_emails", "disable_scheduler", "pause_scheduler"))
    assert not any(frappe.conf.get(flag) for flag in ("saures_telephony_network", "saures_messenger_network",
                                                       "saures_messenger_scheduler"))
    assert not frappe.db.get_single_value("System Settings", "enable_scheduler")
    frappe.set_user("Administrator")
    fields = {
        "Email Account": "name email_id saures_uid saures_validity saures_enabled saures_sync saures_responsible",
        "Email Queue": "name communication status message_id email_account",
        "Communication": "name message_id email_account saures_phase saures_ref_type saures_ref_name",
        telephony.CALL: "name saures_uid saures_audio saures_sha saures_transcript saures_counterparty saures_task",
        speech.OP: "name call_log operation_id status request_key attempts polls transcript segments",
        messenger.ACCOUNT: "name channel employee enabled verified cursor external_id retry_at",
        messenger.DIALOG: "name account peer cp unread",
        messenger.MESSAGE: "name dialog account body status external_id operation event_key blob sha reply lead deal task",
    }
    result = {}
    for kind, keys in fields.items():
        rows = frappe.get_all(kind, fields=keys.split(), order_by="name")
        result[kind] = [len(rows), digest(json.dumps(rows, default=str, sort_keys=True).encode())]
    files = {}
    for name in frappe.get_all("File", filters={"is_private": 1}, pluck="name"):
        item = frappe.get_doc("File", name)
        if item.file_url and item.file_url.startswith("/private/files/"):
            item.validate_file_path()
            files[name] = digest(Path(item.get_full_path()).read_bytes())
    for name in frappe.get_all(telephony.CALL, filters={"saures_audio": ["is", "set"]}, pluck="name"):
        doc = telephony.call_doc(name)
        assert digest(telephony.audio_bytes(doc)) == doc.saures_sha
    for name in frappe.get_all(messenger.MESSAGE, filters={"blob": ["is", "set"]}, pluck="name"):
        doc = frappe.get_doc(messenger.MESSAGE, name)
        assert digest(messenger_files.read(doc)) == doc.sha
    for kind, key in ((messenger.ACCOUNT, "token"), ("Email Account", "password")):
        values = []
        for name in frappe.get_all(kind, pluck="name", order_by="name"):
            doc = frappe.get_doc(kind, name)
            if doc.get(key):
                values.append(digest(doc.get_password(key).encode()))
        result[kind + " keys"] = [len(values), digest(json.dumps(values).encode())]
    result["private files"] = [len(files), digest(json.dumps(files, sort_keys=True).encode())]
    print(json.dumps(result, sort_keys=True))
    frappe.destroy()


if __name__ == "__main__":
    snapshot()
