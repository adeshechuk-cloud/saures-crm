"""Synthetic, headless qualification test. Run in separate processes with the same run ID."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import os
import sys
from threading import Barrier, Thread
from unittest.mock import patch
import wave

import frappe
from saures_crm import bots, mail_transport, speech, telephony
from saures_crm import qualification_journal as journal
from saures_crm.qualification_limits import OutsideScope, Plan, Rule, QUALIFICATION_SITE


def connect():
    frappe.init(QUALIFICATION_SITE, sites_path="sites")
    frappe.connect()
    frappe.set_user("Administrator")
    journal._check_site()
    assert not telephony.network() and not speech._network()
    assert mail_transport.offline_site(frappe.local.site, frappe.conf)
    assert not frappe.db.count("Email Queue")


def denied(fn):
    try:
        fn()
    except (OutsideScope, frappe.PermissionError):
        return
    raise AssertionError("Expected denial")


def reply(request):
    rule = request.rule
    return journal.Reply("confirmed", rule.account, rule.peer, rule.event, rule.sender,
                         provider_id="test-operation" if rule.action.startswith("SpeechKit.") else "",
                         done=rule.action in ("SpeechKit.poll", "SpeechKit.result"))


def request(rule, sample, key):
    method, route = journal.ROUTES[rule.action]
    return journal.Request(rule, key, method, route, sample, filename=rule.filename,
                           provider_id="test-operation" if rule.action in ("SpeechKit.poll", "SpeechKit.result") else "")


def fixtures(start):
    text = b"SAURES synthetic"
    audio = BytesIO()
    with wave.open(audio, "wb") as stream:
        stream.setparams((1, 2, 8000, 0, "NONE", ""))
        stream.writeframes(bytes(16000))
    wav = audio.getvalue()
    email = Rule("Email.send", "smtp.example.invalid", 465, "a@example.invalid", "b@example.invalid",
                 "message-1", sha256(text).hexdigest(), len(text))
    rules = [email, replace(email, action="Email.receive", host="imap.example.invalid", port=993,
                            event="4:1")]
    for channel, host in bots.HOSTS.items():
        incoming = replace(email, action=channel + ".receive", host=host, port=443,
                           account="1001", peer="1002", sender="1002")
        upload = host if channel == "Telegram" else bots.MAX_FILE_UPLOAD[0]
        download = host if channel == "Telegram" else "files.example.invalid"
        rules.extend([incoming, replace(incoming, action=channel + ".download", host=download,
                                       filename="SAURES-sample.txt"),
                      replace(incoming, action=channel + ".upload", host=upload, filename="SAURES-reply.txt"),
                      replace(incoming, action=channel + ".send")])
    history = replace(email, action="WestCall.history", port=443, host="pbx.example.invalid",
                      account="test-line", peer="+70000000001", event="uid-1",
                      history=(start - timedelta(minutes=5), start))
    rules.extend([history, replace(history, action="WestCall.recording", history=None,
                                   digest=sha256(wav).hexdigest(), size=len(wav))])
    submit = Rule("SpeechKit.submit", speech.STT, 443, "test-project", "sample-1", "sample-1",
                  sha256(wav).hexdigest(), len(wav), seconds=1, charge=1515)
    poll = replace(submit, action="SpeechKit.poll", host=speech.OPERATIONS, seconds=0, charge=0)
    rules.extend([submit, poll, replace(poll, action="SpeechKit.result", host=speech.STT)])
    plan = Plan(start, start + timedelta(hours=1), 1515, tuple(rules))
    requests = [request(rule, wav if rule.size == len(wav) else text, f"op-{index}")
                for index, rule in enumerate(rules)]
    return plan, requests


def run_first(plan, requests):
    calls = []

    def simulator(req):
        calls.append(req.rule.action)
        return reply(req)

    for changes in (dict(method="GET"), dict(route="/other"), dict(copies=("x@example.invalid",)),
                    dict(batch_size=2), dict(payload=b"changed"), dict(automatic=True),
                    dict(rule=replace(requests[0].rule, peer="wrong@example.invalid"))):
        denied(lambda: journal.simulate("run", plan, replace(requests[0], **changes), simulator))
    assert not calls and not journal.results("run")
    for item in requests[:13]:
        assert journal.simulate("run", plan, item, simulator) == "confirmed"
    assert len(calls) == 13
    rows = journal.results("run")
    assert len(rows) == 13 and sum(row.reserved for row in rows) == 1515
    assert all(row.status == "confirmed" and row.response_hash for row in rows)
    print("PASS 13 simulator calls, 7 rejected before dispatch, reservation 1515")


def run_second(plan, requests):
    calls = []

    def simulator(req):
        calls.append(req.rule.action)
        return reply(req)

    assert len(journal.results("run")) == 13
    for plan_id, candidate, item in (
        ("run", plan, requests[0]), ("run", plan, replace(requests[0], operation="new-key")),
        ("new-id", plan, replace(requests[0], operation="new-key")),
        ("new-id", replace(plan, rules=plan.rules[::-1]), replace(requests[0], operation="new-key")),
        ("run", replace(plan, budget=3000), requests[13]),
        ("run", plan, replace(requests[13], provider_id="wrong-id")),
        ("run", plan, requests[14]),
    ):
        denied(lambda: journal.simulate(plan_id, candidate, item, simulator))
    assert not calls
    for item in requests[13:]:
        assert journal.simulate("run", plan, item, simulator) == "confirmed"
    assert len(calls) == 2 and len(journal.results("run")) == 15
    assert sum(row.reserved for row in journal.results("run")) == 1515
    print("PASS restart, seven denials, confirmed SpeechKit poll and result")


def failures(plan, requests):
    first = requests[0]
    other = replace(requests[1], operation=first.operation)
    different_plan = replace(plan, rules=(other.rule,), budget=0)
    denied(lambda: journal.simulate("cross-action", different_plan, other, reply))
    assert not journal.results("cross-action")
    print("PASS operation reuse across plans and actions denied")
    for index, outcome in enumerate(("rejected", "timeout", "wrong_peer", "wrong_count", "invalid_result")):
        name = "failure-" + outcome
        rule = replace(first.rule, event=name)
        item = replace(first, rule=rule, operation=name)
        small = replace(plan, rules=(rule,), budget=0)

        def simulator(req):
            if outcome == "timeout":
                raise TimeoutError("synthetic")
            if outcome == "wrong_peer":
                return replace(reply(req), peer="unknown@example.invalid")
            if outcome == "wrong_count":
                return replace(reply(req), count=2)
            if outcome == "invalid_result":
                return None
            return replace(reply(req), status="rejected")

        if outcome == "rejected":
            assert journal.simulate(name, small, item, simulator) == outcome
        else:
            denied(lambda: journal.simulate(name, small, item, simulator))
        assert journal.results(name)[0].status == ("rejected" if index == 0 else "unknown")
        denied(lambda: journal.simulate(name, small, replace(item, operation="retry-" + name), simulator))
    print("PASS rejection, timeout, wrong peer, batch, malformed reply, no retries")


def race(plan, requests):
    rule = replace(requests[0].rule, event="race")
    small = replace(plan, rules=(rule,), budget=0)
    barrier = Barrier(2)
    calls, results = [], []

    def simulator(req):
        calls.append(req.operation)
        return reply(req)

    def worker(index):
        connect()
        try:
            barrier.wait(15)
            item = replace(requests[0], rule=rule, operation=f"race-{index}")
            try:
                results.append(journal.simulate("race", small, item, simulator))
            except OutsideScope:
                results.append("denied")
        finally:
            frappe.destroy()

    threads = [Thread(target=worker, args=(index,)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert len(calls) == 1 and sorted(results) == ["confirmed", "denied"]
    frappe.db.rollback()
    assert len(journal.results("race")) == 1
    print("PASS competing database sessions, one dispatch")


def guard():
    name = frappe.db.get_value(journal.JOURNAL, {"action": "Email.send"}, "name")
    doc = frappe.get_doc(journal.JOURNAL, name)
    denied(lambda: doc.db_set("status", "rejected"))
    frappe.db.rollback()
    doc = frappe.get_doc(journal.JOURNAL, name)
    doc.status = "rejected"
    denied(lambda: doc.save(ignore_permissions=True))
    frappe.db.rollback()
    denied(lambda: frappe.delete_doc(journal.JOURNAL, name, ignore_permissions=True))
    frappe.db.rollback()
    assert frappe.db.get_value(journal.JOURNAL, name, "status") == "confirmed"
    print("PASS native mutation and deletion denied")


def crash(plan, requests):
    submit = replace(requests[12].rule, peer="sample-crash", event="sample-crash")
    small = replace(plan, rules=(submit,))
    item = replace(requests[12], rule=submit, operation="crash")

    def lost_response(req):
        assert journal.results("crash")[0].status == "unknown"
        print("Simulated process exit after provider call", flush=True)
        os._exit(73)

    journal.simulate("crash", small, item, lost_response)


def after_crash(plan, requests):
    submit = replace(requests[12].rule, peer="sample-crash", event="sample-crash")
    small = replace(plan, rules=(submit,))
    item = replace(requests[12], rule=submit, operation="crash-retry")
    rows = journal.results("crash")
    assert len(rows) == 1 and rows[0].status == "unknown" and rows[0].reserved == 1515
    denied(lambda: journal.simulate("crash", small, item, reply))
    denied(lambda: journal.simulate("new-id", small, item, reply))
    print("PASS process loss, unknown and 1515 reserved, no automatic replay")


if __name__ == "__main__":
    connect()
    plan, requests = fixtures(datetime.fromisoformat(sys.argv[2]))
    with patch.object(mail_transport, "public_endpoint", side_effect=AssertionError("DNS prohibited")) as dns:
        actions = {"first": run_first, "second": run_second, "failures": failures, "race": race,
                   "crash": crash, "after-crash": after_crash}
        if sys.argv[1] == "guard":
            guard()
        else:
            actions[sys.argv[1]](plan, requests)
        dns.assert_not_called()
    frappe.destroy()
