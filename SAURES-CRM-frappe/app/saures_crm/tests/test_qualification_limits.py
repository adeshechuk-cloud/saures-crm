from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from importlib.util import find_spec
from io import BytesIO
from unittest import SkipTest, TestCase
from unittest.mock import patch
import wave

if not find_spec("frappe"):
    raise SkipTest("Run in the Frappe image")

from saures_crm import bots, mail_transport, speech, telephony
from saures_crm.qualification_limits import (
    Attempt, OutsideScope, Plan, QUALIFICATION_SITE, Rule, rehearse, validate_plan,
)


class QualificationLimits(TestCase):
    def setUp(self):
        self.start = datetime(2026, 12, 27, 10, tzinfo=timezone.utc)
        self.sample = b"SAURES synthetic"
        self.mail = Rule("Email.send", "smtp.example.invalid", 465, "a@example.invalid",
                         "b@example.invalid", "test-1", sha256(self.sample).hexdigest(), len(self.sample))
        self.plan = Plan(self.start, self.start + timedelta(minutes=10), 0, (self.mail,))
        self.attempt = Attempt(QUALIFICATION_SITE, "Administrator", self.start, self.mail,
                               self.sample, "op-1", "confirmed")

    def test_exact_scope(self):
        self.assertEqual(rehearse(self.plan, [self.attempt]), (1, 0))
        for change in (dict(account="c@example.invalid"), dict(peer="c@example.invalid"),
                       dict(host="other.example.invalid"), dict(port=587), dict(event="test-2")):
            with self.subTest(change=change), self.assertRaises(OutsideScope):
                rehearse(self.plan, [replace(self.attempt, rule=replace(self.mail, **change))])

    def test_unapproved_or_invalid_plan(self):
        for plan in (None, replace(self.plan, rules=()), replace(self.plan, rules=(self.mail, self.mail)),
                     replace(self.plan, budget=True), replace(self.plan, budget=-1),
                     replace(self.plan, expires=self.start), replace(self.plan, starts=self.start.replace(tzinfo=None)),
                     replace(self.plan, expires=self.start + timedelta(hours=2))):
            with self.subTest(plan=plan), self.assertRaises(OutsideScope):
                validate_plan(plan)

    def test_wrong_context_and_batch(self):
        for change in (dict(user="Guest"), dict(site="saures-test.localhost"), dict(automatic=True),
                       dict(at=self.start - timedelta(seconds=1)), dict(at=self.plan.expires),
                       dict(batch_size=2), dict(batch_size=True), dict(private=False),
                       dict(copies=("c@example.invalid",)), dict(payload=b"changed")):
            with self.subTest(change=change), self.assertRaises(OutsideScope):
                rehearse(self.plan, [replace(self.attempt, **change)])

    def test_no_retry_after_unknown_or_rejection(self):
        for outcome in ("unknown", "timeout", "rejected", "confirmed"):
            first = replace(self.attempt, outcome=outcome)
            with self.subTest(outcome=outcome), self.assertRaises(OutsideScope):
                rehearse(self.plan, [first, replace(self.attempt, operation="op-2")])

    def test_mail_and_telephony_limits(self):
        imap = replace(self.mail, action="Email.receive", host="imap.example.invalid", port=993, event="42:7")
        call = replace(self.mail, action="WestCall.history", port=443, host="pbx.example.invalid",
                       account="test-line", peer="+70000000001", event="uid-1",
                       history=(self.start - timedelta(minutes=5), self.start))
        plan = replace(self.plan, rules=(imap, call))
        self.assertEqual(rehearse(plan, [replace(self.attempt, rule=imap),
                                        replace(self.attempt, rule=call, operation="op-2")]), (2, 0))
        for rule in (replace(imap, event="42:*"), replace(self.mail, peer="a@example.invalid,b@example.invalid"),
                     replace(self.mail, host="127.0.0.1"), replace(self.mail, port=25),
                     replace(call, action="WestCall.makeCall"), replace(call, peer="70000000001"),
                     replace(call, history=None), replace(call, history=(self.start - timedelta(hours=1), self.start))):
            with self.subTest(rule=rule), self.assertRaises(OutsideScope):
                validate_plan(replace(plan, rules=(rule,)))

    def test_bot_scopes_and_files(self):
        for channel in ("Telegram", "MAX"):
            msg = replace(self.mail, action=channel + ".send", port=443, host=bots.HOSTS[channel],
                          account="101", sender="202", peer="202")
            host = bots.MAX_FILE_UPLOAD[0] if channel == "MAX" else msg.host
            receive = replace(msg, action=channel + ".receive")
            inbound = replace(self.attempt, rule=receive, operation="inbound")
            upload = replace(msg, action=channel + ".upload", host=host, filename="SAURES-sample.txt")
            attempt = replace(self.attempt, rule=upload, filename="SAURES-sample.txt")
            plan = replace(self.plan, rules=(receive, msg, upload))
            self.assertEqual(rehearse(plan, [inbound, attempt, replace(self.attempt, rule=msg, operation="op-2")]),
                             (3, 0))
            with self.assertRaises(OutsideScope):
                rehearse(plan, [attempt])
            for rule in (replace(msg, peer="203"), replace(msg, sender="203"), replace(msg, account="102"),
                         replace(msg, host="other.example.invalid"), replace(upload, host="other.example.invalid")):
                with self.subTest(rule=rule), self.assertRaises(OutsideScope):
                    rehearse(plan, [replace(self.attempt, rule=rule)])
            for filename in ("test.txt", "../SAURES-sample.txt", "SAURES-sample.pdf", "SAURES-other.txt"):
                with self.subTest(filename=filename), self.assertRaises(OutsideScope):
                    rehearse(plan, [inbound, replace(attempt, filename=filename)])

    def test_audio_reservation_and_operation_binding(self):
        stream = BytesIO()
        with wave.open(stream, "wb") as audio:
            audio.setparams((1, 2, 8000, 0, "NONE", ""))
            audio.writeframes(bytes(16000))
        raw = stream.getvalue()
        submit = Rule("SpeechKit.submit", speech.STT, 443, "test-project", "sample-1",
                      "sample-1", sha256(raw).hexdigest(), len(raw), seconds=1, charge=1515)
        poll = replace(submit, action="SpeechKit.poll", host=speech.OPERATIONS, seconds=0, charge=0)
        result = replace(poll, action="SpeechKit.result", host=speech.STT)
        plan = replace(self.plan, budget=1515, rules=(submit, poll, result))
        first = replace(self.attempt, rule=submit, payload=raw, provider_id="test-id")
        second = replace(first, rule=poll, operation="op-2")
        third = replace(first, rule=result, operation="op-3")
        self.assertEqual(rehearse(plan, [first, second, third]), (3, 1515))
        for bad in (replace(plan, budget=0), replace(plan, rules=(replace(submit, charge=1),)),
                    replace(plan, rules=(replace(submit, seconds=16),))):
            with self.assertRaises(OutsideScope):
                validate_plan(bad)
        for attempts in ([second], [first, third], [first, replace(second, provider_id="foreign")],
                         [first, replace(second, operation="op-1")]):
            with self.assertRaises(OutsideScope):
                rehearse(plan, attempts)

    def test_simulation_never_enables_transport(self):
        with patch.object(mail_transport, "frappe") as framework, \
                patch.object(bots, "frappe", framework), patch.object(telephony, "frappe", framework), \
                patch.object(mail_transport, "public_endpoint") as dns:
            framework.local.site = QUALIFICATION_SITE
            framework.conf = {"saures_messenger_network": 1, "saures_telephony_network": 1}
            rehearse(self.plan, [self.attempt])
            with self.assertRaises(mail_transport.MailError):
                mail_transport.endpoint(self.mail.host, self.mail.port)
            with self.assertRaises(bots.Failure):
                bots._network()
            self.assertFalse(telephony.network())
            self.assertFalse(speech._network())
            dns.assert_not_called()
