"""Synthetic B01. Drop the importer's own uncommitted connection while another session waits."""
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
import json
from secrets import token_hex
import sys
from threading import Event
from unittest.mock import patch

sys.path.insert(0, "/opt/saures")
import ops

cfg = ops.site_config()
if not (__debug__ and ops.SITE == "saures-test.localhost" and cfg.get("saures_b01") == 1
        and cfg.get("saures_local_owner") == ops.owner() and cfg.get("mute_emails") == 1
        and cfg.get("saures_catalog_test_mode") == 1 and cfg.get("saures_messenger_network") == 0):
    raise RuntimeError("Require synthetic B01")

frappe = ops.connect()
from saures_crm import client_import as clients, pipelines
from saures_crm.catalog_import import api, planner
from saures_crm.catalog_import.tables import LABELS


def interrupt(dt, write):
    ready = Event()
    waiting = Event()

    def first():
        frappe.init(ops.SITE)
        frappe.connect()
        try:
            result = write()
            assert frappe.db.sql("select @@in_transaction")[0][0] == 1
            ready.set()
            assert waiting.wait(45)
            frappe.db.close()  # no commit and no explicit rollback
            return result
        finally:
            frappe.destroy()

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(first)
        try:
            if not ready.wait(45):
                future.result()
                raise AssertionError("Writer did not start")
            frappe.db.sql("SET SESSION innodb_lock_wait_timeout=1")
            try:
                frappe.db.get_value("DocType", dt, "name", for_update=True)
            except frappe.QueryTimeoutError:
                frappe.db.rollback()
            else:
                raise AssertionError("Missing concurrent import lock")
        finally:
            waiting.set()
        result = future.result()
        frappe.db.sql("SET SESSION innodb_lock_wait_timeout=15")
        assert frappe.db.get_value("DocType", dt, "name", for_update=True) == dt
        frappe.db.rollback()
        return result


def client():
    ref = "DEMO-" + token_hex(5)
    pipeline = pipelines.default_pipeline("CRM Deal")
    deal = dict(id=ref, source=ref, project=ref, pipeline=pipeline, status=pipelines.first_stage("CRM Deal", pipeline))
    data = dict(display_name=ref, kind="Организация", legal_name=ref, inn="", kpp="", ogrn="",
                city="", phone="", email="")
    batch = json.dumps(dict(mode="synthetic-demo", clients=[dict(id=ref, dealer=False, data=data, deals=[deal])]))
    digest = clients.preview_import(batch)["preview_sha256"]
    frappe.db.rollback()

    def apply():
        result = clients.apply_import(batch, digest)
        (item,) = result["created"]
        return item["records"]

    records = interrupt(clients.api.CP, apply)
    assert all(not frappe.db.exists(dt, name) for dt, name, _ in records)
    for key in (clients.key(ref), clients.key(ref, "cp")):
        assert not frappe.db.exists(api.CREATION_RECEIPT, key)
    assert len(apply()) == len(records)
    assert clients.preview_import(batch)["rows"][0]["action"] == "unchanged"
    frappe.db.rollback()
    print("Client import: blocked contender, disconnect, no rows or receipts, retry OK")


def catalog():
    original = frappe.defaults.get_global_default("currency")
    sku = "DEMO-" + token_hex(4).upper()
    rates = [100, 90, 80, 70, 60, 50, 0]
    batch = dict(source_mode="synthetic", source_label="DEMO", effective_date="2026-01-01",
                 proposed_columns=[dict(source_column=k, column_id=None, column_revision=None,
                                        currency="RUB", vat_mode="included", vat_rate="22") for k in LABELS],
                 rows=[dict(sku=sku, name=sku, category="A", source_status="LISTED", prices=rates)])
    data = b64encode(json.dumps(batch).encode()).decode()
    frappe.db.rollback()

    def apply():
        frappe.defaults.set_global_default("currency", "RUB")
        sha = api.preview_import("json", data)["sha256"]
        plan = api.preview_import("json", data, sha)
        result = api.apply_import("json", data, plan["preview_sha256"], sha)
        assert result["counts"]["create"] == 1
        receipt = result["operation_id"]
        name = frappe.db.get_value(api.CREATION_RECEIPT, receipt, "target_name")
        assert name and frappe.db.exists("CRM Product", name)
        return name, receipt

    cache = frappe.client_cache
    def scoped(fn):
        def call(key, *args, **kwargs):
            if key != "defaults::__default":
                return fn(key, *args, **kwargs)
        return call
    with patch.object(cache, "get_value", scoped(cache.get_value)), patch.object(cache, "set_value", scoped(cache.set_value)):
        name, receipt = interrupt("CRM Product", apply)
        assert not frappe.db.exists("CRM Product", name)
        assert not frappe.db.exists(api.CREATION_RECEIPT, receipt)
        assert frappe.defaults.get_global_default("currency") == original
        new, operation = apply()
        row = api.snapshot(frappe.get_doc("CRM Product", new))
        assert [row[key] for key in planner.RATES] == list(map(str, rates))
        frappe.db.rollback()
        assert not frappe.db.exists("CRM Product", new)
        assert not frappe.db.exists(api.CREATION_RECEIPT, operation)
        assert frappe.defaults.get_global_default("currency") == original
    print("Prices: blocked contender, disconnect, no product or receipt, seven prices on retry, currency restored")


try:
    client()
    catalog()
finally:
    frappe.db.rollback()
    frappe.destroy()
