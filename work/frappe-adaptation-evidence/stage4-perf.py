"""Run via docker exec -i <local backend> env/bin/python - on synthetic CRM only."""
import os
from statistics import median
from time import perf_counter
from uuid import uuid4

import frappe

os.chdir("sites")
frappe.init("saures-test.localhost")
frappe.connect()
from saures_crm.pipelines import KEY, board, catalog, default_pipeline

dt = "CRM Lead"
tag = "CFGPerf" + uuid4().hex[:10]
if frappe.conf.get("saures_catalog_test_mode") != 1:
    raise RuntimeError("Only synthetic CRM")
before = frappe.db.count(dt)
try:
    pipe = next(p for p in catalog()["pipelines"] if p.kind == dt and p.name != default_pipeline(dt))
    stage = next(s.name for s in pipe.stages if s.type == "Open" and not s.custom_saures_archived)
    field = next(f.fieldname for f in frappe.get_all("Custom Field", filters={"dt": dt, "fieldtype": "Int",
                   "fieldname": ["like", "custom_cfg_%"]}, fields=["fieldname"]))
    cp = frappe.db.get_value("Saures Counterparty", {}, "name")
    columns = ["name", "lead_name", "first_name", "status", KEY, "custom_saures_counterparty",
               "lead_owner", "owner", "creation", "modified", "modified_by", field]
    now = frappe.utils.now()
    rows = [(tag + str(i), tag, tag, stage, pipe.name, cp, "Administrator", "Administrator",
             now, now, "Administrator", i) for i in range(1000)]
    frappe.db.bulk_insert(dt, columns, rows)
    timings = []
    for page in range(1, 6):
        started = perf_counter()
        result = board(dt, pipe.name, q=tag, field=field, value="100", upper="349", sort=field,
                       direction="asc", page=page)
        timings.append(round((perf_counter() - started) * 1000, 1))
        assert sum(row["count"] for row in result["totals"]) == 250
        assert [row[field] for row in result["rows"]] == list(range(50 + 50 * page, 100 + 50 * page))
    print("1000 rows, 250 matching, 5 pages. ms", timings, "median", median(timings))
finally:
    frappe.db.rollback()
    assert not frappe.db.exists(dt, {"lead_name": tag})
    assert frappe.db.count(dt) == before
    print("Rolled back, count", before)
    frappe.destroy()
