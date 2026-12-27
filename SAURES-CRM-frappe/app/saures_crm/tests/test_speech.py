from datetime import datetime, timedelta
from importlib.util import find_spec
import io
import json
from unittest import SkipTest, TestCase
from unittest.mock import patch
import wave

if not find_spec("frappe"):
    raise SkipTest("Run SpeechKit tests in the Frappe CRM image")

import frappe
from saures_crm import speech


class SpeechTests(TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 27, 10)
        self.doc = frappe._dict(name="test", saures_seconds=1, saures_channels=1,
                                saures_audio="audio", saures_sha="1" * 64, saures_cost=0,
                                start_time=self.now, type="Incoming", saures_employee="employee")
        self.cfg = frappe._dict(speech_enabled=1, speech_verified=1, consent=1, min_seconds=1,
                                max_seconds=1800, tariff_until=self.now.date(), tariff_rate=101,
                                daily_count=2, daily_seconds=30, daily_limit=3030,
                                monthly_limit=6060, speech_checked=self.now)
        out = io.BytesIO()
        with wave.open(out, "wb") as wav:
            wav.setparams((1, 2, 8000, 0, "NONE", ""))
            wav.writeframes(bytes(16000))
        self.data = out.getvalue()

    def test_pcm_and_payload(self):
        speech._validate_wav(self.data, self.doc)
        payload = json.loads(speech._payload(self.data))
        self.assertEqual(payload["recognitionModel"]["audioFormat"],
                         {"containerAudio": {"containerAudioType": "WAV"}})
        self.assertEqual(payload["recognitionModel"]["languageRestriction"]["languageCode"], ["ru-RU"])
        self.assertNotIn("uri", payload)
        for bad in (self.data[:-1], b"RIFF", b"a" * (speech.westcall.MAX_AUDIO + 1)):
            with self.assertRaises(frappe.ValidationError):
                speech._validate_wav(bad, self.doc)
        self.doc.saures_seconds = 2
        with self.assertRaises(frappe.ValidationError):
            speech._validate_wav(self.data, self.doc)

    def test_budget_and_tariff(self):
        self.assertEqual(speech._cost(1, 1), 1515)
        self.assertEqual(speech._cost(16, 2), 1616)
        usage = dict(daily=1515, monthly=4545, seconds=29, count=1)
        self.assertTrue(speech._fits(self.cfg, usage, 1, 1515))
        for field in usage:
            self.assertFalse(speech._fits(self.cfg, {**usage, field: usage[field] + 1}, 1, 1515))
        with patch.object(speech, "now_datetime", return_value=self.now):
            self.assertTrue(speech._configured(self.cfg, self.doc))
            self.assertFalse(speech._configured(self.cfg, self.doc, True))
            self.cfg.update(auto=1, auto_users='["employee"]', auto_types='["Incoming"]',
                            auto_since=self.now)
            self.assertFalse(speech._configured(self.cfg, self.doc, True))
            self.cfg.auto_since -= timedelta(seconds=1)
            self.assertTrue(speech._configured(self.cfg, self.doc, True))
            self.cfg.tariff_until -= timedelta(days=1)
            self.assertFalse(speech._configured(self.cfg, self.doc))

    def test_result_stream(self):
        def event(**body):
            return json.dumps(dict(result=dict(channelTag="0", **body)), indent=2).encode()

        final = event(audioCursors=dict(finalIndex="0"), final=dict(
            alternatives=[dict(text="тест", startTimeMs="18", endTimeMs="200", confidence=0.9)]))
        refinement = event(finalRefinement=dict(finalIndex="0", normalizedText=dict(
            alternatives=[dict(text="Тест.")])))
        stream = event(partial=dict()) + final + b"\n" + refinement
        self.assertEqual(speech._parse_result(stream), [
            dict(text="Тест.", channel="0", start_ms=18, end_ms=200, confidence=0.9)])
        for bad in (refinement, final + final, stream[:-1], stream + b'{"error":{}}',
                    event(partial=dict())):
            with self.assertRaises(ValueError):
                speech._parse_result(bad)

    def test_post_timeout_and_worker_restart(self):
        op = frappe._dict(name="op", call_log=self.doc.name, audio=self.doc.saures_audio,
                          audio_sha=self.doc.saures_sha, seconds=1, channels=1, profile=speech.PROFILE,
                          settings_revision=str(self.cfg.speech_checked), status="queued", creation=self.now)
        with patch.object(speech, "now_datetime", return_value=self.now), \
                patch.object(speech, "frappe") as framework, \
                patch.object(speech, "telephony") as telephony, \
                patch.object(speech, "_headers", return_value={}), \
                patch.object(speech, "_save"), \
                patch.object(speech, "_submit", side_effect=TimeoutError) as submit:
            framework.get_doc.return_value = op
            telephony.settings.return_value = self.cfg
            telephony.call_doc.return_value = self.doc
            telephony.audio_bytes.return_value = self.data
            speech._step(op.name)
            self.assertEqual(op.status, "unknown")
            speech._step(op.name)
            op.status = "sending"
            op.started = self.now - timedelta(minutes=3)
            speech._step(op.name)
            self.assertEqual(op.status, "unknown")
            submit.assert_called_once()
            self.assertEqual(op.attempts, 1)
            framework.db.commit.assert_called_once()

    def test_failed_job_does_not_block_next(self):
        with patch.object(speech, "_admin"), patch.object(speech, "_network", return_value=True), \
                patch.object(speech, "frappe") as framework, \
                patch.object(speech, "now_datetime", return_value=self.now), \
                patch.object(speech, "_step", side_effect=[RuntimeError, None]) as step:
            framework.conf = {}
            framework.get_all.return_value = ["bad", "next"]
            speech.tick()
            self.assertEqual([call.args[0] for call in step.call_args_list], ["bad", "next"])
            framework.db.rollback.assert_called_once()
            framework.db.set_value.assert_called_once()
            self.assertEqual(framework.db.set_value.call_args.args[:3], (speech.OP, "bad", "modified"))
            self.assertEqual(framework.db.commit.call_count, 2)

    def test_poll_only_known_id(self):
        headers = {"Authorization": "Api-Key synthetic"}
        with patch.object(speech.telephony, "https") as https:
            https.side_effect = [
                b'{"id":"known","done":false}',
                b'{"id":"known","done":true}',
                b'{"result":{"audioCursors":{"finalIndex":"0"},"final":{"alternatives":[{"text":"test"}]}}}',
                b'{"id":"known","done":true,"error":{"code":13}}',
                b'{"id":"other","done":true}',
            ]
            self.assertIsNone(speech._poll(headers, "known"))
            self.assertEqual(speech._poll(headers, "known")[0]["text"], "test")
            self.assertEqual(speech._poll(headers, "known"), [])
            with self.assertRaises(ValueError):
                speech._poll(headers, "known")
            self.assertTrue(all(call.args[2] == "GET" for call in https.call_args_list))

    def test_unknown_reserve_survives_month_boundary(self):
        with patch.object(speech, "frappe") as framework:
            framework.db.sql.return_value = [
                frappe._dict(status="unknown", creation=datetime(2026, 11, 30),
                             seconds=1, estimate=1515),
                frappe._dict(status="completed", creation=datetime(2026, 12, 25),
                             seconds=1, estimate=1515),
            ]
            self.assertEqual(speech._usage(self.now.date(), lock=True), dict(
                daily=1515, monthly=3030, count=1, seconds=1, confirmed=None))
            self.assertIn("FOR UPDATE", framework.db.sql.call_args.args[0])
