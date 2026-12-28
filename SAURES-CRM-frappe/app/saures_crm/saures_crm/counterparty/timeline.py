"""Bounded merge of already-authorized events. Never count or cache hidden rows."""
from datetime import date, datetime

from .validation import clean

PAGE_SIZE = 25
CHANNELS = ("crm", "mail", "call", "Telegram Bot", "Telegram Business", "Telegram Personal", "MAX")
TYPES = ("mail", "call", "message", "task", "comment", "note", "change", "conversion", "file")


def key(event):
    return event["stamp"], event["id"]


def _day(value):
    return date.fromisoformat(clean(value, "date", 10)).isoformat() if value else ""


class Page:
    size = PAGE_SIZE

    def __init__(self, channel="", event_type="", employee="", from_date="", to_date="", search="", cursor=""):
        self.channel = clean(channel or "", "channel")
        self.event_type = clean(event_type or "", "event_type")
        if self.channel and self.channel not in CHANNELS or self.event_type and self.event_type not in TYPES:
            raise ValueError("Неизвестный фильтр истории")
        self.employee = clean(employee or "", "employee").casefold()
        self.search = clean(search or "", "search").casefold()
        self.start, self.end = _day(from_date), _day(to_date)
        if self.end and self.start > self.end:
            raise ValueError("Неверный период")
        self.before = None
        if cursor:
            stamp, identity = clean(cursor, "cursor", 300).split("|", 1)
            self.before = datetime.fromisoformat(stamp).isoformat(" ", timespec="microseconds"), identity
        self.events = []
        self.last_contact = self.next_task = None

    def full_before(self, stamp):
        # MariaDB collation and integer task names may order ties differently.
        return len(self.events) > self.size and stamp < self.events[-1]["stamp"]

    def add(self, event, *, external=False, upcoming=False):
        if external and (not self.last_contact or key(event) > key(self.last_contact)):
            self.last_contact = event
        if upcoming and (not self.next_task or (event["due_date"], event["id"]) <
                         (self.next_task["due_date"], self.next_task["id"])):
            self.next_task = event
        day = event["stamp"][:10]
        if (self.before and key(event) >= self.before
                or self.channel and self.channel != event["channel"]
                or self.event_type and self.event_type != event["event_type"]
                or self.employee and self.employee != (event["employee"] or "").casefold()
                or day < self.start or self.end and day > self.end):
            return
        if self.search:
            values = [event.get(k) for k in ("summary", "status", "employee", "contact", "lead", "deal", "task")]
            values.extend(f["filename"] for f in event["files"])
            if not any(self.search in str(value).casefold() for value in values if value):
                return
        self.events.append(event)
        self.events.sort(key=key, reverse=True)
        del self.events[self.size + 1:]

    def result(self):
        events = self.events[:self.size]
        cursor = "|".join(key(events[-1])) if len(self.events) > self.size else None
        return dict(events=events, next_cursor=cursor, last_contact=self.last_contact, next_task=self.next_task)
