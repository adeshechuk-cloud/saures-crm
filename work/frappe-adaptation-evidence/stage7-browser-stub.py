"""Only for the disposable, isolated stage 7 backend. No worker or scheduler."""
import os

import frappe
from frappe.app import application as frappe_app
from saures_crm import speech, telephony


def available():
    return bool(frappe.local.site == "saures-test.localhost"
                and frappe.conf.saures_local_owner == os.environ["SAURES_OWNER"]
                and frappe.conf.saures_catalog_test_mode and frappe.conf.disable_scheduler
                and not telephony.network())


def offline(*args, **kwargs):
    raise AssertionError("Provider transport disabled in browser QA")


telephony.https = offline
speech._network = available


def application(environ, start_response):
    def mark(status, headers, exc_info=None):
        return start_response(status, headers + [("X-Saures-QA", "stage7-offline")], exc_info)

    return frappe_app(environ, mark)
