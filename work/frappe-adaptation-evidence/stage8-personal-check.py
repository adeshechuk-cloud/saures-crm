"""Run in a one-off synthetic ops container with the QA client on PYTHONPATH."""
import json
import os
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.utils import now_datetime

frappe.init("saures-test.localhost", sites_path="sites")
frappe.connect()
assert frappe.conf.saures_local_owner == os.environ["SAURES_OWNER"]
frappe.set_user("Administrator")
from saures_crm import messenger as m, personal_telegram as p

assert not p.profiles()
from personal_sim import OfflineClient as client

for flag, value in (("disable_scheduler", "0"), ("mute_emails", "0"), ("saures_messenger_network", 1)):
    with patch.dict(frappe.conf, {flag: value}):
        assert not p.profiles()
with patch.dict(os.environ, {"SAURES_SITE": "other.localhost"}):
    assert not p.profiles()
first, second = p.profiles()
staff = "business-ui@example.test"
assert frappe.db.exists("User", staff)


def denied(fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except (frappe.PermissionError, frappe.ValidationError):
        return
    raise AssertionError(fn.__name__)


def erased(name):
    assert not frappe.db.exists("__Auth", {"doctype": m.ACCOUNT, "name": name, "fieldname": "token"})
    assert not m._account(name).token


def step(name, action, **kwargs):
    return p.manage(name, action, **kwargs)


frappe.set_user(staff)
denied(p.start, "unknown")
a = p.start(first)["name"]
assert step(a, "cancel")["step"] is None
erased(a)
p.start(first)
frappe.db.set_value(m.ACCOUNT, a, "checked", now_datetime() - timedelta(minutes=6))
assert step(a, "code", proof="00000")["error"]
erased(a)
p.start(first)
for _ in range(3):
    assert step(a, "code", proof="11111")["error"]
erased(a)
assert p.start(first)["step"] == "code"
denied(step, a, "dialogs")
assert step(a, "code", proof="00000")["step"] == "password"
denied(step, a, "code", proof="00000")
assert step(a, "password", proof="demo-error")["error"]
assert step(a, "password", proof="demo-ok")["verified"]
denied(p.start, first)
b = p.start(second)["name"]
assert step(b, "code", proof="00000")["verified"]
assert a != b
for n in [a, b]:
    raw = m._account(n).get_password("token")
    secret = json.loads(raw)["session"]
    assert len(secret) > 300 and "challenge" not in raw and "demo-ok" not in raw
    assert secret not in json.dumps(m.accounts(), default=str)
    stored = frappe.db.get_value("__Auth", {"doctype": m.ACCOUNT, "name": n, "fieldname": "token"}, "password", order_by="name")
    assert stored and secret not in stored
    assert not frappe.db.count(m.DIALOG, {"account": n}) or m._account(n).synced
    denied(m.sync, n)
assert [d["peer"] for d in step(a, "dialogs")["dialogs"]] == ["81", "82"]
for peer, days in [("81", 31), ("99", 7), ("98", 1), ("7001", 1), ("999", 1)]:
    denied(step, a, "history", peer=peer, days=days)
assert not client.reads
print("PASS login, expiry, attempt limit, 2FA, encrypted sessions, no automatic reads", flush=True)
for days, count in [(1, 2), (7, 3), (30, 4), (30, 4)]:
    assert step(a, "history", peer="81", days=days)["matched"] == count
assert step(b, "history", peer="81", days=1)["matched"] == 2
assert all(peer == 81 for _, peer in client.reads)
assert frappe.db.count(m.DIALOG, {"account": a}) == 1
dialog = frappe.db.get_value(m.DIALOG, {"account": a, "peer": "81"}, "name")
rows = m.thread(dialog)
assert len([r for r in rows if r.external_id in ("1", "2", "3", "4", "5")]) == 4
assert [r.direction for r in rows if r.external_id == "4"] == ["out"]
parent = next(r for r in rows if r.external_id == "5")
assert "<b>" in parent.body and "&lt;b&gt;" in frappe.db.get_value(m.MESSAGE, parent.name, "body")
with patch.object(m, "_dialog", side_effect=frappe.PermissionError):
    denied(step, a, "history", peer="81", days=1)
assert len(client.reads) == 5
frappe.set_user("Administrator")
assert all(x["name"] not in (a, b) for x in m.accounts())
for fn, args in [(m.thread, (dialog,)), (p.manage, (a, "dialogs")), (m.check, (a,)), (m.forget, (a,))]:
    denied(fn, *args)
frappe.set_user(staff)
print("PASS history windows, deduplication, owner, access recheck, markup", flush=True)
op = str(uuid4())
out = m.send(dialog, "Тест ответа", op, reply=parent.name)
assert out["status"] == "Принято провайдером" and out == m.send(dialog, "Тест ответа", op, reply=parent.name)
assert client.sends == [(7001, 81, 5)]
doc = frappe.get_doc(m.MESSAGE, out["name"])
doc.status = m.PENDING
doc.stamp = now_datetime() - timedelta(minutes=6)
m._store(doc)
assert any(x.name == doc.name and x.status == m.UNKNOWN for x in m.thread(dialog))
m.reconcile(doc.name, "found")
frappe.db.set_value(m.ACCOUNT, a, "retry_at", now_datetime() + timedelta(seconds=120))
assert not step(a, "revoke")["enabled"]
denied(step, a, "history", peer="81", days=1)
frappe.db.set_value(m.ACCOUNT, a, "retry_at", None)
assert not step(a, "revoke")["configured"]
erased(a)
assert len(m.thread(dialog)) >= 5
denied(step, a, "dialogs")
assert step(b, "dialogs")["dialogs"]
state = p._read(m._account(b))
frappe.cache.delete(client.cache_key(state["profile"], state["session"]))
assert not step(b, "dialogs")["verified"]
erased(b)
frappe.db.commit()
print("PASS reply, idempotency, recovery, FloodWait, revocation, preserved history", flush=True)
frappe.destroy()
