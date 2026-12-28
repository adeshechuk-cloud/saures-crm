"""Offline regression for the chronological merge, independent of a Frappe site."""
import unittest

from saures_crm.counterparty.timeline import Page, PAGE_SIZE


def event(index, **extra):
    return dict({"stamp": "2026-12-01 12:30:00.000000", "id": f"Comment:{index:03d}",
                 "event_type": "comment", "channel": "crm", "employee": "Manager@example.invalid",
                 "summary": "Встреча", "files": []}, **extra)


class TimelineTest(unittest.TestCase):
    def test_ties_cursor_and_newer_insert(self):
        rows = [event(i) for i in range(PAGE_SIZE * 2)]
        first = Page()
        for row in rows:
            first.add(row)
        result = first.result()
        self.assertEqual(result["events"], rows[::-1][:PAGE_SIZE])
        second = Page(cursor=result["next_cursor"])
        for row in [event(100), *reversed(rows)]:
            second.add(row)
        self.assertEqual(second.result()["events"], rows[::-1][PAGE_SIZE:])
        self.assertIsNone(second.result()["next_cursor"])

    def test_filters_before_pagination_and_no_wildcards(self):
        page = Page(channel="mail", event_type="mail", from_date="2026-12-01", to_date="2026-12-01",
                    employee="manager@example.invalid", search="счёт_%")
        file = event(0, channel="mail", event_type="mail", files=[{"filename": "Счёт_%.pdf"}])
        for i in range(60):
            page.add(event(i))
        for changes in (dict(channel="crm"), dict(event_type="comment"), dict(employee="new"),
                        dict(stamp="2026-12-02 00:00:00.000000"), dict(stamp="2026-11-30 23:59:59.999999"),
                        dict(files=[{"filename": "Счёт_2.pdf"}])):
            page.add(dict(file, **changes))
        page.add(file)
        self.assertEqual(page.result()["events"], [file])
        self.assertIsNone(page.result()["next_cursor"])

    def test_last_contact_and_next_task_are_card_level(self):
        page = Page(search="без совпадений")
        page.add(event(0, stamp="2026-12-03 00:00:00.000000"))
        page.add(event(1, status="Результат неизвестен", channel="MAX"))
        latest = event(2, channel="Telegram Business")
        page.add(latest, external=True)
        page.add(event(1, channel="mail"), external=True)
        upcoming = event(3, event_type="task", due_date="2027-01-02")
        page.add(upcoming, upcoming=True)
        page.add(event(4, event_type="task", due_date="2027-01-03"), upcoming=True)
        page.add(event(5, event_type="task", due_date="2027-01-01", status="Canceled"))
        self.assertEqual(page.result(), dict(last_contact=latest, next_task=upcoming, events=[], next_cursor=None))

    def test_bad_filter_rejected(self):
        for filters in (dict(cursor="all"), dict(cursor=["bad"]), dict(search=["like", "%"]),
                        dict(channel="Unknown"), dict(event_type="Unknown"), dict(from_date="2026-02-29"),
                        dict(from_date="2026-12-31", to_date="2026-12-01")):
            with self.subTest(filters=filters), self.assertRaises(ValueError):
                Page(**filters)
