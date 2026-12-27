"""Offline rehearsal of a single, bounded provider check.

This module has no network or credential access. A successful rehearsal
never enables a transport or authorizes a live request.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import re
import wave

import frappe

from . import bots, mail, mail_transport, messenger_files, speech, westcall
from .counterparty.install import QUALIFICATION_SITE


class OutsideScope(ValueError):
    """Fixed reasons only. Do not copy identifiers or payloads into errors."""


def require(condition, reason):
    if not condition:
        raise OutsideScope(reason)


@dataclass(frozen=True)
class Rule:
    action: str
    host: str
    port: int
    account: str
    peer: str
    # Exact event, UIDVALIDITY:UID for IMAP, local sample key for SpeechKit.
    event: str
    digest: str
    size: int
    sender: str = ""
    seconds: int = 0
    charge: int = 0  # 1/10000 RUB, same unit as SpeechKit
    filename: str = ""
    history: tuple[datetime, datetime] | None = None


@dataclass(frozen=True)
class Plan:
    starts: datetime
    expires: datetime
    budget: int
    rules: tuple[Rule, ...]


@dataclass(frozen=True)
class Attempt:
    site: str
    user: str
    at: datetime
    rule: Rule
    payload: bytes
    operation: str
    outcome: str
    automatic: bool = False
    batch_size: int = 1
    copies: tuple[str, ...] = ()
    private: bool = True
    filename: str = ""
    provider_id: str = ""


def validate_rule(rule):
    require(type(rule) is Rule and all(type(value) is str for value in (
        rule.action, rule.host, rule.account, rule.peer, rule.event, rule.digest, rule.sender
    )), "invalid rule")
    require(all(type(value) is int and value >= 0 for value in (
        rule.port, rule.size, rule.seconds, rule.charge
    )), "invalid limits")
    require(re.fullmatch(r"[a-zA-Z0-9_.:@-]{1,140}", rule.event), "invalid event")
    require(re.fullmatch(r"[0-9a-f]{64}", rule.digest) and 0 < rule.size <= bots.MAX_FILE,
            "invalid sample")
    channel, _, action = rule.action.partition(".")
    require(rule.action in {
        "Email.receive", "Email.send", "Telegram.receive", "Telegram.send",
        "Telegram.download", "Telegram.upload", "MAX.receive", "MAX.send",
        "MAX.download", "MAX.upload", "WestCall.history", "WestCall.recording",
        "SpeechKit.submit", "SpeechKit.poll", "SpeechKit.result",
    }, "unsupported operation")
    protocol = {"Email.receive": "IMAP", "Email.send": "SMTP"}.get(rule.action, "HTTPS")
    try:
        mail_transport.validate_host(rule.host, rule.port, protocol)
    except mail_transport.MailError:
        raise OutsideScope("invalid endpoint") from None
    if action in ("upload", "download"):
        require(type(rule.filename) is str and re.fullmatch(r"SAURES-[a-z0-9-]{1,48}\.txt", rule.filename),
                "only a synthetic TXT is allowed")
    else:
        require(rule.filename == "", "unexpected attachment")
    if rule.action == "WestCall.history":
        require(type(rule.history) is tuple and len(rule.history) == 2
                and all(type(value) is datetime and value.tzinfo is timezone.utc for value in rule.history)
                and timedelta(0) < rule.history[1] - rule.history[0] <= timedelta(minutes=15),
                "invalid history interval")
    else:
        require(rule.history is None, "unexpected history interval")
    if channel == "Email":
        for address in (rule.account, rule.peer):
            try:
                valid = address and mail.addresses(address) == address and "," not in address
            except frappe.ValidationError:
                raise OutsideScope("invalid mailbox") from None
            require(valid, "single mailbox required")
        require(rule.account != rule.peer, "distinct mailboxes required")
        if action == "receive":
            require(re.fullmatch(r"[1-9][0-9]{0,9}:[1-9][0-9]{0,9}", rule.event)
                    and all(int(n) <= 4294967295 for n in rule.event.split(":")), "invalid UID")
    elif channel in bots.HOSTS:
        require(all(re.fullmatch(r"[1-9][0-9]{0,19}", value)
                    for value in (rule.account, rule.peer, rule.sender)), "invalid bot identity")
        require(rule.account not in (rule.sender, rule.peer), "bot cannot be its own peer")
        if channel == "Telegram":
            require(rule.sender == rule.peer and rule.host == bots.HOSTS[channel], "invalid private chat")
        elif action == "download":
            require(rule.host not in (*bots.HOSTS.values(), bots.MAX_FILE_UPLOAD[0]), "invalid CDN")
        else:
            expected = bots.MAX_FILE_UPLOAD[0] if action == "upload" else bots.HOSTS[channel]
            require(rule.host == expected, "wrong bot endpoint")
    elif channel == "WestCall":
        require(re.fullmatch(r"[a-zA-Z0-9_.@-]{1,100}", rule.account)
                and westcall.normalize(rule.peer) == rule.peer, "invalid line or number")
    else:
        expected = speech.OPERATIONS if action == "poll" else speech.STT
        require(rule.host == expected and re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", rule.account)
                and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", rule.peer), "invalid SpeechKit target")
        require(rule.event == rule.peer, "operation ID mismatch")
        if action == "submit":
            require(1 <= rule.seconds <= 15 and rule.charge >= speech._cost(rule.seconds, 1),
                    "missing audio limit or reservation")
    if rule.action != "SpeechKit.submit":
        require(not rule.seconds and not rule.charge, "unexpected charge or duration")
    if channel not in bots.HOSTS:
        require(not rule.sender, "unexpected sender")


def validate_plan(plan):
    require(type(plan) is Plan and type(plan.rules) is tuple and 1 <= len(plan.rules) <= 15,
            "missing plan or invalid rule count")
    require(type(plan.budget) is int and plan.budget >= 0, "invalid budget")
    require(all(type(value) is datetime and value.tzinfo is timezone.utc
                for value in (plan.starts, plan.expires))
            and timedelta(0) < plan.expires - plan.starts <= timedelta(hours=1), "invalid time window")
    by_action = {}
    for rule in plan.rules:
        validate_rule(rule)
        require(rule.action not in by_action, "duplicate rule")
        by_action[rule.action] = rule
    require(sum(rule.charge for rule in plan.rules) <= plan.budget, "budget exceeded")
    for channel in bots.HOSTS:
        bot_rules = [rule for rule in plan.rules if rule.action.startswith(channel + ".")]
        require(len({(r.account, r.peer, r.sender) for r in bot_rules}) <= 1, "mixed bot identities")
        for action in ("download", "upload"):
            if channel + "." + action in by_action:
                require(channel + ".receive" in by_action, "missing inbound event")
                require(by_action[channel + "." + action].event == by_action[channel + ".receive"].event,
                        "unexpected file event")
    for action in ("WestCall.recording", "SpeechKit.poll", "SpeechKit.result"):
        if action in by_action:
            origin = "WestCall.history" if action.startswith("WestCall") else "SpeechKit.submit"
            require(origin in by_action, "missing prerequisite")
            first, target = by_action[origin], by_action[action]
            require((first.account, first.peer, first.event) == (target.account, target.peer, target.event),
                    "mixed operation scope")
            if origin == "WestCall.history":
                require(first.host == target.host, "unexpected recording host")
    return by_action


def check_payload(attempt):
    rule = attempt.rule
    require(type(attempt.payload) is bytes and len(attempt.payload) == rule.size
            and sha256(attempt.payload).hexdigest() == rule.digest, "sample mismatch")
    if rule.action in ("SpeechKit.submit", "WestCall.recording"):
        try:
            duration, channels = westcall.wav(attempt.payload)
        except (ValueError, EOFError, wave.Error, OverflowError):
            raise OutsideScope("invalid WAV") from None
        if rule.action == "SpeechKit.submit":
            require((duration, channels) == (rule.seconds, 1), "audio mismatch")
    if rule.action.endswith((".download", ".upload")):
        require(attempt.filename == rule.filename, "unexpected file name")
        try:
            messenger_files.validate(attempt.filename, attempt.payload)
        except frappe.ValidationError:
            raise OutsideScope("invalid file") from None
    else:
        require(attempt.filename == "", "unexpected attachment")


def check_attempt(plan, rules, attempt, used, operations, previous):
    require(type(attempt) is Attempt and attempt.site == QUALIFICATION_SITE
            and attempt.user == "Administrator" and attempt.automatic is False, "wrong execution context")
    require(type(attempt.batch_size) is int and attempt.batch_size == 1
            and attempt.copies == () and attempt.private is True, "bulk or unapproved recipient")
    require(type(attempt.at) is datetime and attempt.at.tzinfo is timezone.utc
            and previous <= attempt.at < plan.expires, "outside time window")
    rule = attempt.rule
    validate_rule(rule)
    require(rules.get(rule.action) == rule, "outside scope")
    require(type(attempt.operation) is str and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", attempt.operation)
            and attempt.operation not in operations and rule.action not in used, "repeat forbidden")
    check_payload(attempt)
    if rule.action.endswith((".download", ".upload")):
        require(rule.action.split(".")[0] + ".receive" in used, "unconfirmed inbound event")
    if rule.action == "WestCall.history":
        require(rule.history[1] <= attempt.at, "history interval has not ended")
    if rule.action == "WestCall.recording":
        require("WestCall.history" in used, "unconfirmed call")


def rehearse(plan, attempts):
    """Check proposed operations in order, never execute them."""
    rules = validate_plan(plan)
    used = set()
    operations = set()
    reserved = 0
    speech_id = None
    previous = plan.starts
    for attempt in attempts:
        check_attempt(plan, rules, attempt, used, operations, previous)
        previous = attempt.at
        rule = attempt.rule
        if rule.action == "SpeechKit.submit":
            require(type(attempt.provider_id) is str and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", attempt.provider_id),
                    "missing SpeechKit operation ID")
            speech_id = attempt.provider_id
        elif rule.action in ("SpeechKit.poll", "SpeechKit.result"):
            require(speech_id and attempt.provider_id == speech_id, "unconfirmed operation")
            if rule.action == "SpeechKit.result":
                require("SpeechKit.poll" in used, "missing status check")
        else:
            require(attempt.provider_id == "", "unexpected provider ID")
        used.add(rule.action)
        operations.add(attempt.operation)
        reserved += rule.charge
        if attempt.outcome != "confirmed":
            raise OutsideScope("stop and reconcile before any further operation")
    require(bool(used), "empty rehearsal")
    return len(used), reserved
