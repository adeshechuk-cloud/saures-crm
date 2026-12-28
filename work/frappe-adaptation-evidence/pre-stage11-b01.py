"""Synthetic B01 integration checks. Run with the built backend's env/bin/python -B -."""
from concurrent.futures import ThreadPoolExecutor
import json
from secrets import token_hex
import sys
from threading import Barrier
from unittest.mock import patch

sys.path.insert(0, "/opt/saures")
import ops

cfg = ops.site_config()
if not (__debug__ and ops.SITE == "saures-test.localhost" and cfg.get("saures_b01") == 1
        and cfg.get("saures_local_owner") == ops.owner() and cfg.get("mute_emails") == 1
        and cfg.get("saures_catalog_test_mode") == 1 and cfg.get("saures_messenger_network") == 0):
    raise RuntimeError("Require B01 with disabled transport")

frappe = ops.connect()
from saures_crm import bots, client_import as imp, messenger as m, pipelines, telephony


def rotation():
    ident = int(token_hex(6), 16)
    old, new, other = (f"{ident}:{token_hex(16)}" for _ in range(3))
    def exchange(channel, token, method, params):
        assert channel == "Telegram" and method == "getMe"
        if token == old and revoked:
            return dict(ok=False, error_code=401, description=old)
        return dict(ok=True, result=dict(id=ident + int(token == other), is_bot=True, first_name="QA"))

    revoked = False
    with patch.object(bots, "exchange", side_effect=exchange):
        args = ("B01 " + str(ident), "Telegram", "Administrator")
        name = m.save(*args, token=old)
        assert m.check(name)["verified"]
        m.toggle(name, 1)
        m._apply(m._account(name, True), dict(peer="1", sender="1", title="Synthetic", external_id="1",
                 stamp=telephony.utc_now(), edited=None, body="before", attachment="", filename="",
                 source="", mime="", size=0))
        dialog = frappe.db.get_value(m.DIALOG, {"account": name}, "name")
        revoked = True
        rejected = m.check(name)
        assert not rejected["enabled"] and old not in str(rejected)
        for token in (other, new):
            m.save(*args, name=name, token=token)
            doc = m._account(name, True)
            assert not doc.enabled and not doc.verified and doc.get_password("token") == token
            result = m.check(name)
            assert bool(result["verified"]) == (token == new)
            assert all(secret not in str(result) for secret in (old, new, other))
        m.toggle(name, 1)
        assert m._ready(m._account(name, True)) == new
        assert any(row.body == "before" for row in m.thread(dialog))
    print("TG-03 PASS simulated getMe, 401, foreign identity, recheck, same account history", flush=True)


def consent():
    user = frappe.get_doc(dict(doctype="User", email=token_hex(6) + "@example.com", first_name="Test",
                              user_type="System User", send_welcome_email=0)).insert()
    doc = frappe.new_doc(m.ACCOUNT)
    doc.update(dict(title="B01", channel=m.personal.CHANNEL, employee=user.name, cursor="ready", enabled=1, verified=1))
    m._store(doc)
    user.enabled = 0
    user.save()
    user.enabled = 1
    user.save()
    frappe.set_user(user.name)
    try:
        with patch.object(m.personal, "_run") as provider:
            m.personal._poll(doc.name)
            provider.assert_not_called()
        current = m._account(doc.name, True)
        assert not current.enabled and current.cursor == "revoke" and not current.verified
    finally:
        frappe.set_user("Administrator")
    print("P2 PASS disabled and re-enabled User, queued poll has no provider call", flush=True)


def race(same):
    prefix = "DEMO-" + token_hex(5)
    pipeline = pipelines.default_pipeline("CRM Deal")
    status = pipelines.first_stage("CRM Deal", pipeline)
    barrier = Barrier(2)
    def apply(i):
        frappe.init(ops.SITE)
        frappe.connect()
        try:
            ref = prefix + str(0 if same else i)
            source = "DEMO-" + ("Case" if same or i else "case") + prefix[5:]
            data = dict(display_name=ref, kind="Организация", legal_name=ref, inn="", kpp="", ogrn="",
                        city="", phone="", email="")
            deal = dict(id=ref, source=source, project=ref, pipeline=pipeline, status=status)
            batch = json.dumps(dict(mode="synthetic-demo", clients=[dict(id=ref, dealer=False, data=data, deals=[deal])]))
            preview = imp.preview_import(batch)
            cid = frappe.db.sql("select connection_id()")[0][0]
            barrier.wait(timeout=90)
            try:
                result = imp.apply_import(batch, preview["preview_sha256"])
                assert len(result["created"]) == 1
                frappe.db.commit()
                return cid, ref, batch
            except frappe.ValidationError as exc:
                assert str(exc) in ("Stale preview", "Duplicate project source"), str(exc)
                frappe.db.rollback()
                return cid, None, None
        finally:
            frappe.destroy()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(apply, range(2)))
    assert len({cid for cid, _, _ in results}) == 2
    (ref, batch), = [(ref, batch) for _, ref, batch in results if ref]
    frappe.db.rollback()
    assert imp.preview_import(batch)["rows"][0]["action"] == "unchanged"
    assert frappe.db.count(imp.api.CP, {"display_name": ["like", prefix + "%"]}) == 1
    assert imp.rollback_import(ref)["rolled_back"]
    frappe.db.commit()
    assert imp.rollback_import(ref)["replayed"]
    assert imp.preview_import(batch)["rows"][0]["action"] == "rolled_back"
    print("MariaDB PASS", "identical" if same else "conflicting case", "one winner, replay, archive", flush=True)


try:
    for test in sys.argv[1:] or ("rotation", "consent", "same", "case"):
        if test in ("same", "case"):
            race(test == "same")
        else:
            {"rotation": rotation, "consent": consent}[test]()
        frappe.db.rollback()
finally:
    frappe.db.rollback()
    frappe.destroy()
