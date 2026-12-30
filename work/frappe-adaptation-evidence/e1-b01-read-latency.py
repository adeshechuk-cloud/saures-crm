"""Append to e1-migration-site.py and call read_latency() in a one-shot clone ops process."""
from contextlib import redirect_stderr, redirect_stdout
import os
import json
import time


def summary(samples, attempts):
    samples.sort()
    result = dict(attempts=attempts, samples=len(samples), errors=attempts - len(samples))
    for p in (50, 95, 99):
        rank = (p * len(samples) - 1) // 100
        result[f"p{p}_ms"] = samples[rank] / 1_000_000 if samples else None
    return result


def measure_reads(api, tag):
    def page():
        return api.list_counterparties(q=tag, page=1)

    def parties(response):
        rows = response["rows"]
        require(len(rows) == 2 and response["next_page"] is None, "Unexpected page")
        return {row["display_name"]: row["name"] for row in rows}

    # Warm up both permission-checked UI methods and resolve the card via the list.
    expected = parties(page())
    require(set(expected) == {tag, tag + "-separate"} and len(set(expected.values())) == 2
            and all(expected.values()), "Unexpected fixture")
    name = expected[tag]

    def card():
        return api.get_counterparty(name=name)

    def correct(response):
        row = response["counterparty"]
        return row["name"] == name and row["display_name"] == tag and response["limit"] == 50

    require(correct(card()), "Unexpected card")
    calls = (("list", page, lambda result: parties(result) == expected), ("card", card, correct))
    timings = {"list": [], "card": []}
    attempts = 100
    for _ in range(attempts):
        for label, read, valid in calls:
            try:
                start = time.perf_counter_ns()
                response = read()
                elapsed = time.perf_counter_ns() - start
                if valid(response):
                    timings[label].append(elapsed)
            except Exception:
                # Exceptions and invalid responses both count as failed attempts.
                # Never emit response bodies or exception messages.
                continue
    return dict(completed=all(len(rows) == attempts for rows in timings.values()),
                scope="synthetic clone, warm server methods only, no HTTP or serialization",
                full_nfr=False, warmup_per_operation=1, page_limit=50, rows=len(expected),
                **{label: summary(rows, attempts) for label, rows in timings.items()})


def read_latency():
    with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
        ops, tag = checked_site(True)
        frappe = ops.connect()
        try:
            from saures_crm.counterparty import api
            ops.require_no_gateway(frappe)
            staff = tag + "-staff@example.test"
            frappe.set_user(staff)
            require(api.site_gate() == staff and api.STAFF <= set(frappe.get_roles(staff)),
                    "Unexpected staff context")
            api.check_staff(staff)
            report = measure_reads(api, tag)
        finally:
            try:
                frappe.db.rollback()
            finally:
                frappe.destroy()
    print(json.dumps(report))
