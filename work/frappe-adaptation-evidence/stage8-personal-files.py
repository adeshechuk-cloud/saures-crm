"""Integration test for the isolated personal Telegram site. Run from bench root."""
from base64 import b64decode, b64encode
from hashlib import sha256
import os
from datetime import datetime, timezone
from time import sleep
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.utils.background_jobs import get_queue
from telethon import errors

from personal_sim import OfflineClient as client, cycle, sample
from saures_crm import messenger as m, messenger_files as files, personal_telegram as p

STAFF = "business-ui@example.test"
EXTENSIONS = [ext[1:] for ext in files.MIME]


def connect():
    frappe.init("saures-test.localhost")
    frappe.connect()
    frappe.set_user("Administrator")
    assert p._worker_allowed()
    frappe.set_user(STAFF)


def deny(fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except (frappe.PermissionError, frappe.ValidationError):
        return
    raise AssertionError(fn.__name__)


def run_job():
    frappe.db.commit()
    frappe.destroy()
    cycle()
    connect()


def row_count():
    return frappe.db.count(m.MESSAGE, {"dialog": dialog})


def inject(*ext):
    client.inject(name, "82", ext)
    frappe.db.commit()


os.chdir("sites")
connect()
profile = p.profiles()[1]
existing = next((a for a in m.accounts() if a["title"] == profile and a["channel"] == p.CHANNEL), None)
if existing and existing["configured"]:
    assert not p.manage(existing["name"], "revoke")["configured"]
name = p.start(profile)["name"]
assert p.manage(name, "code", proof="00000")["verified"]
assert p.manage(name, "history", peer="82", days=1)["matched"] == 2
dialog = frappe.db.get_value(m.DIALOG, {"account": name, "peer": "82"}, "name")
assert dialog
initial = row_count()
temporary = SimpleNamespace(id=6, chat_id=82, sender_id=82, out=False, date=datetime.now(timezone.utc),
                            raw_text="Temporary", edit_date=None, ttl_period=120,
                            **client.document(6, "in.txt", 3, "text/plain"))
for attr in ("ttl_period", "noforwards"):
    setattr(temporary, attr, 120)
    with patch.object(client, "get_messages", return_value=[temporary]):
        assert not p._metadata(temporary)["source"]
        assert not p.manage(name, "history", peer="82", days=1)["matched"]
    setattr(temporary, attr, None)
temporary.media.ttl_seconds = 60
with patch.object(client, "get_messages", return_value=[temporary]):
    assert not p._metadata(temporary)["source"]
    assert not p.manage(name, "history", peer="82", days=1)["matched"]
temporary.id = -2
with patch.object(client, "get_messages", return_value=[temporary]):
    assert p.watch(dialog, 1)["error"]
assert not p.watched(m._public(m._account(name)))
print("PASS temporary and protected messages, invalid starting point", flush=True)
inject("text")
assert p.watch(dialog, 1)["watching"]
assert next(d for d in m.dialogs() if d.name == dialog).watching
inject(*EXTENSIONS)
client.inject(name, "81", ["txt"])
assert p.watch(dialog, 1)["watching"]
frappe.db.commit()
frappe.set_user("Administrator")
assert not get_queue(m.SYNC_QUEUE).count
p.process_sync("wrong-site")
assert row_count() == initial
p.tick()
p.tick()
assert get_queue(m.SYNC_QUEUE).count == 1
run_job()
print("RQ", row_count() - initial, "new messages", flush=True)
assert row_count() == initial + len(EXTENSIONS)
rows = [r for r in m.thread(dialog) if r.direction == "in" and r.attachment][-10:]
assert len(rows) == 10
for row in rows:
    doc = frappe.get_doc(m.MESSAGE, row.name)
    assert doc.source and doc.available and not doc.blob and not doc.sha
assert not client.downloads
run_job()
assert row_count() == initial + 10
print("PASS selected peer, consent boundary, lazy files, repeated background worker", flush=True)

frappe.set_user("Administrator")
deny(m.download, rows[0].name)
deny(p.watch, dialog, 0)
frappe.set_user(STAFF)
deny(m.send, dialog, "", str(uuid4()), filename="bad.txt", content="AA==")
deny(m.send, dialog, "a" * 1025, str(uuid4()), filename="ok.txt", content="QQ==")
assert not client.uploads
original = client.get_messages


async def replaced(self, *args, **kwargs):
    message = await original(self, *args, **kwargs)
    message.document.id += 1
    return message


with patch.object(client, "get_messages", replaced):
    deny(m.download, rows[0].name)
assert not client.downloads
assert not frappe.db.get_value(m.MESSAGE, rows[0].name, "blob")
print("PASS cross-user, bad content, caption length, replaced attachment", flush=True)
for ext in EXTENSIONS:
    incoming = next(r for r in reversed(m.thread(dialog)) if r.direction == "in" and r.filename == "in." + ext)
    raw = sample(ext)
    sha = sha256(raw).hexdigest()
    before = len(client.downloads)
    for _ in range(2):
        data = m.download(incoming.name)
        assert data["sha"] == sha and b64decode(data["content"]) == raw
    assert len(client.downloads) == before + 1
    op = str(uuid4())
    args = (dialog, "" if ext == "txt" else "Файл", op, incoming.name, "out." + ext, b64encode(raw).decode())
    result = m.send(*args)
    assert result["status"] == "Принято провайдером", result["status"]
    assert m.send(*args) == result
    assert client.uploads[-1] == (7002, 82, "out." + ext, sha, int(incoming.external_id))
    assert b64decode(m.download(result["name"])["content"]) == raw
    for n in (incoming.name, result["name"]):
        doc = frappe.get_doc(m.MESSAGE, n)
        item = frappe.get_doc("File", doc.blob)
        assert item.is_private and item.file_url.startswith("/private/files/") and item.get_content() != raw
        assert doc.sha == sha and files.read(doc) == raw
    frappe.db.commit()
    print("PASS", ext, len(raw), sha[:12], flush=True)
    sleep(1.05)
assert len(client.uploads) == 10

before = row_count()
inject("text", "text")
apply = m._apply
count = 0


def crash(*args):
    global count
    apply(*args)
    count += 1
    if count == 2:
        raise RuntimeError("Synthetic failure after partial writes")


frappe.set_user("Administrator")
with patch.object(m, "_apply", crash):
    p.process_sync(m._site_id())
assert count == 2 and row_count() == before
frappe.set_user(STAFF)
run_job()
assert row_count() == before + 2
assert not p.watch(dialog, 0)["watching"]
inject("text")
run_job()
assert row_count() == before + 2
assert p.watch(dialog, 1)["watching"]
inject("text")
run_job()
assert row_count() == before + 3
print("PASS atomic rollback, recovery, pause, resume without backfill", flush=True)
inject("txt")
run_job()
pending = m.thread(dialog)[-1]
assert pending.filename == "in.txt" and not pending.sha
with patch.object(client, "get_messages", side_effect=errors.FloodWaitError(None, capture=45)):
    deny(m.download, pending.name)
assert m._account(name).retry_at
frappe.db.set_value(m.ACCOUNT, name, "retry_at", None)
state = p._read(m._account(name))
frappe.cache.delete(client.cache_key(profile, state["session"]))
deny(m.download, pending.name)
assert not m._account(name).token and not m._account(name).enabled
run_job()
assert row_count() == before + 4
assert m.download(rows[0].name)["sha"]
print("PASS rate limit, expired session, previous private copy, no further polling", flush=True)
frappe.destroy()
