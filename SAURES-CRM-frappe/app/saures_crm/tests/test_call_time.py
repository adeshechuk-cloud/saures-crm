"""WestCall instants must survive site time zone changes and repeated hours."""
from datetime import datetime, timedelta
from importlib.util import find_spec
from unittest import SkipTest, TestCase
from unittest.mock import Mock, patch

if not find_spec("frappe"):
    raise SkipTest("Run call log tests in the Frappe CRM image")

import frappe
from saures_crm import telephony as phone


class Call(frappe._dict):
    def set(self, field, value):
        self[field] = value


class CallClock(TestCase):
    def setUp(self):
        self.cfg = frappe._dict(host="test.invalid", consent=1, retention=30, west_enabled=1,
                                west_verified=1, west_confirmed=1)
        self.doc = Call()
        self.start = datetime(2026, 1, 1, 21, 30)
        self.row = dict(UID="test-1", start=self.start, type="in", client="101", via="102",
                        account="demo", record="audio", duration="10")
        self.framework = Mock(ValidationError=frappe.ValidationError)
        self.framework.db.get_value.return_value = None
        self.framework.new_doc.return_value = self.doc
        self.framework.get_doc.return_value = self.doc
        self.zone = Mock(return_value="Europe/Moscow")
        self.save = Mock()
        self.enterContext(patch.multiple(phone, frappe=self.framework, now_datetime=Mock(return_value=self.start),
                                        get_system_timezone=self.zone, _matches=Mock(return_value=[]),
                                        save_call=self.save, settings=Mock(return_value=self.cfg),
                                        call_doc=Mock(return_value=self.doc), detail=Mock(), _record=Mock()))

    def apply(self, **changes):
        phone._apply(self.cfg, self.row | changes, {}, {}, True)
        self.framework.db.get_value.return_value = self.doc.id

    def check_download(self, expected):
        with patch.object(phone.westcall, "history", return_value=([self.row], False)) as history:
            phone.download.__wrapped__(self.doc.id)
        history.assert_called_once_with(phone.https, self.cfg, expected, expected + timedelta(seconds=1))
        phone._record.assert_called_once_with(self.cfg, self.doc, "audio")

    def test_download_uses_original_utc_after_midnight_and_zone_switch(self):
        self.apply()
        self.assertEqual(self.doc.start_time, datetime(2026, 1, 2, 0, 30))
        self.zone.return_value = "UTC"
        self.check_download(self.start)

    def test_replay_preserves_identity_and_utc_in_new_zone(self):
        self.apply()
        self.zone.return_value = "Asia/Kathmandu"
        self.apply()
        self.framework.new_doc.assert_called_once_with(phone.CALL)
        self.assertEqual(self.doc.saures_start_utc, self.start)
        self.assertEqual(self.doc.start_time, datetime(2026, 1, 2, 0, 30))
        answer = phone._display_time(dict(self.doc))
        self.assertEqual(answer["start_time"], datetime(2026, 1, 2, 3, 15))
        self.assertNotIn("saures_start_utc", answer)

    def test_repeated_hour_is_not_the_same_instant(self):
        self.zone.return_value = "Europe/Berlin"
        first, second = datetime(2026, 10, 25, 0, 30), datetime(2026, 10, 25, 1, 30)
        self.apply(start=first)
        self.assertEqual(self.doc.start_time, phone.site_time(second))
        with self.assertRaises(frappe.ValidationError):
            self.apply(start=second)
        self.save.assert_called_once()

    def test_second_occurrence_survives_database_roundtrip(self):
        self.zone.return_value = "Europe/Berlin"
        self.row["start"] = datetime(2026, 10, 25, 1, 30)
        self.apply()
        self.doc.start_time = self.doc.start_time.replace(fold=0)
        self.check_download(self.row["start"])

    def test_legacy_replay_records_only_confirmed_start(self):
        self.apply()
        self.doc.pop("saures_start_utc", None)
        with self.assertRaises(frappe.ValidationError):
            self.apply(start=self.start + timedelta(seconds=1))
        self.assertNotIn("saures_start_utc", self.doc)
        self.apply()
        self.assertEqual(self.doc.saures_start_utc, self.start)

    def test_changed_number_still_rejected(self):
        self.apply()
        self.zone.return_value = "UTC"
        with self.assertRaises(frappe.ValidationError):
            self.apply(client="103")
        self.save.assert_called_once()

    def test_no_guess_for_unconfirmed_legacy_download(self):
        self.apply()
        self.doc.pop("saures_start_utc")
        with patch.object(phone.westcall, "history") as history:
            with self.assertRaises(frappe.ValidationError):
                phone.download.__wrapped__(self.doc.id)
            self.doc.saures_audio = "already-stored"
            phone.download.__wrapped__(self.doc.id)
            history.assert_not_called()

    def test_legacy_repeated_hour_needs_reconciliation(self):
        self.zone.return_value = "Europe/Berlin"
        when = datetime(2026, 10, 25, 1, 30)
        self.apply(start=when)
        self.doc.pop("saures_start_utc")
        for instant in (when, when - timedelta(hours=1)):
            with self.assertRaises(frappe.ValidationError):
                self.apply(start=instant)
        self.assertNotIn("saures_start_utc", self.doc)

    def test_timezone_change_does_not_trigger_retroactive_callback(self):
        self.apply(type="missed")
        self.cfg.update(auto_task=1, task_since=datetime(2026, 1, 2, 1))
        self.zone.return_value = "Asia/Kathmandu"
        with patch.object(phone, "_callback") as callback:
            phone._apply(self.cfg, self.row | dict(type="missed"), {}, {}, False)
            callback.assert_not_called()
