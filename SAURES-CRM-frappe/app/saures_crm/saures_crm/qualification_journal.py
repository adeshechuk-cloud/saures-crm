"""A durable boundary for local provider simulators. No live transport or RPC."""
from contextvars import ContextVar
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
import re

import frappe

from . import qualification_limits as limits
from .counterparty import api
from .counterparty.install import is_qualification
from .fields import _lock_name


JOURNAL = "Saures Qualification Request"
_writing = ContextVar("qualification_journal_write", default=None)
ROUTES = {
    "Email.send": ("SMTP", "DATA"),
    "Email.receive": ("IMAP", "UID FETCH"),
    "Telegram.receive": ("POST", "/getUpdates"),
    "Telegram.send": ("POST", "/sendMessage"),
    "Telegram.download": ("GET", "/file"),
    "Telegram.upload": ("POST", "/sendDocument"),
    "MAX.receive": ("GET", "/updates"),
    "MAX.send": ("POST", "/messages"),
    "MAX.download": ("GET", "/file"),
    "MAX.upload": ("POST", "/api/upload.do"),
    "WestCall.history": ("POST", "/sys/crm_api.wcgp"),
    "WestCall.recording": ("GET", "/recording"),
    "SpeechKit.submit": ("POST", "/stt/v3/recognizeFileAsync"),
    "SpeechKit.poll": ("GET", "/operations"),
    "SpeechKit.result": ("GET", "/stt/v3/getRecognition"),
}


@dataclass(frozen=True)
class Request:
    rule: limits.Rule
    operation: str
    method: str
    route: str
    payload: bytes
    batch_size: int = 1
    copies: tuple[str, ...] = ()
    private: bool = True
    automatic: bool = False
    filename: str = ""
    provider_id: str = ""


@dataclass(frozen=True)
class Reply:
    status: str
    account: str
    peer: str
    event: str
    sender: str = ""
    count: int = 1
    provider_id: str = ""
    done: bool = False


def guard(doc, method=None):
    if doc.doctype == "DocShare":
        if doc.share_doctype == JOURNAL:
            raise frappe.PermissionError
        return
    if doc is not _writing.get() or method not in ("before_insert", "before_validate", "on_change"):
        raise frappe.PermissionError


def _check_site():
    if (not is_qualification() or api.site_gate(write=True) != "Administrator"
            or any(frappe.conf.get(key) for key in ("saures_messenger_network", "saures_telephony_network",
                                                   "saures_messenger_scheduler"))
            or frappe.db.get_single_value("System Settings", "enable_scheduler")):
        raise frappe.PermissionError


def _digest(value):
    data = json.dumps(value, sort_keys=True, default=datetime.isoformat, separators=(",", ":"))
    return sha256(data.encode()).hexdigest()


def _save(doc):
    token = _writing.set(doc)
    try:
        doc.save(ignore_permissions=True)
        frappe.db.commit()
    except BaseException:
        frappe.db.rollback()
        raise
    finally:
        _writing.reset(token)


def _reserve(plan_id, plan, request):
    limits.require(type(plan_id) is str and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", plan_id),
                   "invalid plan ID")
    limits.require(type(request) is Request and type(request.rule) is limits.Rule
                   and all(type(value) is str for value in (request.method, request.route, request.provider_id,
                                                           request.filename)), "invalid request")
    rules = limits.validate_plan(plan)
    fingerprint = _digest(asdict(replace(plan, rules=tuple(rules[key] for key in sorted(rules)))))
    plan_key = _digest(plan_id)
    lock = _lock_name(JOURNAL)
    limits.require(frappe.db.sql("SELECT GET_LOCK(%s, 0)", (lock,))[0][0] == 1, "journal busy")
    try:
        # Locking read avoids a stale snapshot after a concurrent commit.
        rows = frappe.db.sql(
            """SELECT plan_id, plan_hash, action, operation, reserved, status, provider_id_hash
               FROM `tabSaures Qualification Request` WHERE plan_id=%s OR plan_hash=%s FOR UPDATE""",
            (plan_key, fingerprint), as_dict=True)
        limits.require(all(row.plan_hash == fingerprint and row.plan_id == plan_key for row in rows), "plan changed")
        limits.require(all(row.status == "confirmed" for row in rows), "review previous result")
        used = {row.action: row for row in rows}
        operation = request.operation
        attempt = limits.Attempt(
            frappe.local.site, frappe.session.user, datetime.now(timezone.utc), request.rule,
            request.payload, operation, "pending", request.automatic, request.batch_size,
            request.copies, request.private, request.filename, request.provider_id)
        limits.check_attempt(plan, rules, attempt, used, {row.operation for row in rows}, plan.starts)
        rule = request.rule
        limits.require((request.method, request.route) == ROUTES[rule.action], "unexpected route")
        limits.require(sum(row.reserved for row in rows) + rule.charge <= plan.budget, "budget exceeded")
        operation_key = _digest(operation)
        limits.require(not frappe.db.get_value(JOURNAL, {"operation": operation_key}, "name", for_update=True),
                       "operation already used")
        if rule.action in ("SpeechKit.poll", "SpeechKit.result"):
            limits.require("SpeechKit.submit" in used and type(request.provider_id) is str
                           and _digest(request.provider_id) == used["SpeechKit.submit"].provider_id_hash,
                           "unknown recognition ID")
            if rule.action == "SpeechKit.result":
                limits.require("SpeechKit.poll" in used, "missing completed poll")
        else:
            limits.require(request.provider_id == "", "unexpected provider ID")
        doc = frappe.new_doc(JOURNAL)
        doc.update(dict(plan_id=plan_key, plan_hash=fingerprint, action=rule.action, operation=operation_key,
                        request_hash=_digest([asdict(rule), request.method, request.route, request.provider_id]),
                        budget=plan.budget, reserved=rule.charge, status="unknown"))
        # An interrupted process must leave a durable, non-retryable reservation.
        _save(doc)
        return doc
    except BaseException:
        frappe.db.rollback()
        raise
    finally:
        frappe.db.sql("SELECT RELEASE_LOCK(%s)", (lock,))


def _record(doc, request, reply):
    rule = request.rule
    limits.require(type(reply) is Reply and type(reply.status) is str and type(reply.count) is int and reply.count == 1
                   and type(reply.done) is bool and type(reply.provider_id) is str
                   and (reply.account, reply.peer, reply.sender, reply.event)
                   == (rule.account, rule.peer, rule.sender, rule.event), "unexpected simulator reply")
    limits.require(reply.status in ("confirmed", "rejected"), "unconfirmed reply")
    if reply.status == "rejected" and rule.action in ("SpeechKit.poll", "SpeechKit.result"):
        limits.require(reply.provider_id == request.provider_id and not reply.done, "unexpected rejection")
        doc.provider_id_hash = _digest(reply.provider_id)
    elif reply.status == "confirmed" and rule.action.startswith("SpeechKit."):
        limits.require(re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", reply.provider_id), "invalid recognition ID")
        if rule.action != "SpeechKit.submit":
            limits.require(reply.provider_id == request.provider_id and reply.done, "recognition incomplete")
        doc.provider_id_hash = _digest(reply.provider_id)
    else:
        limits.require(not reply.provider_id and not reply.done, "unexpected reply metadata")
    doc.response_hash = _digest(asdict(reply))
    doc.status = reply.status
    _save(doc)
    return doc.status


def simulate(plan_id, plan, request, simulator):
    """Run one simulator call in a dedicated qualification transaction."""
    _check_site()
    doc = _reserve(plan_id, plan, request)
    try:
        limits.require(datetime.now(timezone.utc) < plan.expires, "expired before dispatch")
        return _record(doc, request, simulator(request))
    except Exception:
        frappe.db.rollback()
        raise limits.OutsideScope("unknown result; reconcile before continuing") from None


def results(plan_id):
    _check_site()
    limits.require(type(plan_id) is str and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", plan_id),
                   "invalid plan ID")
    return frappe.get_all(JOURNAL, filters={"plan_id": _digest(plan_id)}, order_by="creation asc",
                          fields=["action", "operation", "budget", "reserved", "status", "response_hash"])
