"""After restarting B01, check DEMO receipts and roll back a price test."""
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
import json
from secrets import token_hex
import sys
from threading import Barrier
from unittest.mock import patch

sys.path.insert(0, "/opt/saures")
import ops

cfg = ops.site_config()
if not (__debug__ and ops.SITE == "saures-test.localhost" and cfg.get("saures_b01") == 1
        and cfg.get("saures_local_owner") == ops.owner() and cfg.get("mute_emails") == 1
        and cfg.get("saures_catalog_test_mode") == 1 and cfg.get("saures_messenger_network") == 0):
    raise RuntimeError("Require synthetic B01")

frappe = ops.connect()
from saures_crm import client_import as imp
from saures_crm.catalog_import import api, planner
from saures_crm.catalog_import.tables import LABELS


def archived_receipts():
    receipts = frappe.get_all(imp.api.CREATION_RECEIPT, filters={"target_doctype": imp.api.CP},
                              fields=["name", imp.BATCH])
    names = []
    for receipt in receipts:
        batch = json.loads(receipt[imp.BATCH] or "{}")
        if "rollback" in batch or "projects" not in batch:
            continue
        ref = batch["source"]
        if (len(ref) == 16 and ref.startswith("DEMO-") and receipt.name == imp.key(ref)
                and batch["projects"] in ([[ref, "DEMO-Case" + ref[5:-1]]], [[ref, "DEMO-case" + ref[5:-1]]])):
            assert imp.rollback_import(ref)["replayed"]
            names.append(receipt.name)
    frappe.db.rollback()
    assert len(names) >= 2
    print("Archived client imports replayed after restart", len(names))
    return sorted(names)[:2]


def lock_cycle(names):
    barrier = Barrier(2)
    def worker(index):
        frappe.init(ops.SITE)
        frappe.connect()
        try:
            def lock(n):
                assert frappe.db.get_value(imp.api.CREATION_RECEIPT, names[n], "name", for_update=True)
            frappe.db.sql("SET SESSION innodb_lock_wait_timeout=15")
            lock(index)
            barrier.wait(timeout=30)
            try:
                lock(1-index)
                return "held"
            except frappe.QueryDeadlockError:
                return "deadlock"
        finally:
            frappe.db.rollback()
            frappe.destroy()
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(worker, (0, 1))) == ["deadlock", "held"]
    for name in names:
        assert frappe.db.get_value(imp.api.CREATION_RECEIPT, name, "name", for_update=True)
    frappe.db.rollback()
    print("MariaDB PASS one deadlock victim, both locks acquired after rollback")


def prices():
    sku = "DEMO-" + token_hex(4).upper()
    def apply(prices):
        batch = dict(source_mode="synthetic", source_label="DEMO", effective_date="2026-01-01",
                     proposed_columns=[dict(source_column=k, column_id=None, column_revision=None,
                                            currency="RUB", vat_mode="included", vat_rate="22") for k in LABELS],
                     rows=[dict(sku=sku, name=sku, category="A", source_status="LISTED", prices=prices)])
        data = b64encode(json.dumps(batch).encode()).decode()
        sha = api.preview_import("json", data)["sha256"]
        plan = api.preview_import("json", data, sha)
        return api.apply_import("json", data, plan["preview_sha256"], sha)
    assert apply([100, 90, 80, 70, 60, 50, 0])["counts"]["create"] == 1
    partial = ["", 0, None, "73.12", None, None, None]
    change = apply(partial)
    assert change["counts"]["update"] == 1
    name = change["rows"][0]["native_name"]
    row = api.snapshot(frappe.get_doc("CRM Product", name))
    assert [row[key] for key in planner.RATES] == ["100","0","80","73.12","60","50","0"]
    assert apply(partial)["operation_id"] is None
    frappe.db.rollback()
    assert not frappe.db.exists("CRM Product", name)
    assert not frappe.db.exists(imp.api.CREATION_RECEIPT, change["operation_id"])
    print("MariaDB PASS synthetic partial prices including zero, replay, atomic rollback")


try:
    if "receipts" in sys.argv:
        lock_cycle(archived_receipts())
    if "prices" in sys.argv:
        original = frappe.defaults.get_global_default("currency")
        if original != "RUB":
            try:
                prices()
            except frappe.ValidationError as error:
                assert "Site currency must be explicitly configured as RUB" in str(error)
                print("Non-RUB currency rejected")
            else:
                raise AssertionError("Price confirmation allowed")
            frappe.db.rollback()
        # Avoid sharing a transaction-local currency through Redis.
        cache = frappe.client_cache
        read, write = cache.get_value, cache.set_value
        def private_defaults(fn):
            def scoped(key, *args, **kwargs):
                if key != "defaults::__default":
                    return fn(key, *args, **kwargs)
            return scoped
        with patch.object(cache, "get_value", private_defaults(read)), patch.object(cache, "set_value", private_defaults(write)):
            try:
                frappe.defaults.set_global_default("currency", "RUB")
                assert frappe.defaults.get_global_default("currency") == "RUB"
                prices()
            finally:
                frappe.db.rollback()
            assert frappe.defaults.get_global_default("currency") == original
        print("Currency restored")
finally:
    frappe.db.rollback()
    frappe.destroy()
