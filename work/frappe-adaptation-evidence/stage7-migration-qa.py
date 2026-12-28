"""Run inside a fresh isolated bench with stage7-qa.py and stage7-followup-qa.py.
Use seed on a0e8b9a, check after each migrate, acl once, finish after UI submission.
No worker, external transport or real credential is needed.
"""
import sys
from pathlib import Path

for fixture in ("stage7-qa.py", "stage7-followup-qa.py"):
    path = Path(__file__).with_name(fixture) if __file__ != "<stdin>" else Path("/tmp") / fixture
    exec(compile(path.read_text().partition('\nif __name__ == "__main__":')[0], str(path), "exec"))

STATE = Path("sites") / SITE / "private" / "stage7-check.json"


def schema(current):
    columns = set(frappe.db.get_table_columns(speech.OP))
    assert {"previous_hash", "queued_at"} & columns == ({"previous_hash", "queued_at"} if current else set())
    indexes = frappe.db.sql("SHOW INDEX FROM `tabSaures Speech Operation`", as_dict=True)
    assert any(row.Column_name == "audio_sha" and row.Seq_in_index == 1 for row in indexes) == current


def fingerprint():
    calls = []
    for i, name in enumerate(NAMES):
        doc = tel.call_doc(name)
        calls.append([name, doc.saures_uid, doc.saures_employee, doc.saures_audio, doc.saures_sha,
                      doc.saures_cost, doc.saures_task, doc.saures_transcript, doc.saures_counterparty,
                      sorted(doc.get_crm_references().items())])
        if i != 2:
            file = frappe.get_doc("File", doc.saures_audio)
            assert file.is_private and file.file_url.startswith("/private/files/")
            assert tel.audio_bytes(doc) == wav(i) and doc.saures_sha == sha256(wav(i)).hexdigest()
            data = Path(file.get_full_path()).read_bytes()
            assert data != wav(i)
            calls[-1].append(sha256(data).hexdigest())
    assert frappe.db.count(tel.CALL) == 6 and frappe.db.count(speech.OP) == 2
    ops = frappe.db.sql("""SELECT name, creation, call_log, audio_sha, profile, status, estimate,
        attempts, operation_id, transcript, segments FROM `tabSaures Speech Operation` ORDER BY creation""")
    assert [row[5] for row in ops] == ["completed", "unknown"]
    keys = frappe.db.sql("""SELECT fieldname, password FROM __Auth WHERE doctype=%s
        AND encrypted=1 ORDER BY fieldname""", tel.SETTINGS)
    assert len(keys) == 2 and all(value not in (TOKEN, KEY) for _, value in keys)
    return sha256(json.dumps([calls, ops, keys, TOKEN, KEY], default=str).encode()).hexdigest()


def seed():
    schema(False)
    assert not STATE.exists() and not frappe.db.count(tel.CALL)
    with patch.object(tel, "https", transport):
        for fn in (settings, sync, links, recordings, queue, access):
            run("legacy", fn)
        tel.save(dict(daily_limit=100000, monthly_limit=100000, daily_count=20))
        frappe.db.commit()
    with STATE.open("x") as stream:
        json.dump({"tag": TAG, "digest": fingerprint()}, stream)


def check():
    schema(True)
    assert fingerprint() == state["digest"]
    assert not frappe.db.sql("""SELECT name FROM `tabSaures Speech Operation`
        WHERE queued_at IS NOT NULL OR previous_hash IS NOT NULL""")
    assert not frappe.db.sql("""SELECT name FROM `tabSaures Speech Operation`
        WHERE status='cancelled' AND (attempts>0 OR started IS NOT NULL OR COALESCE(operation_id,'')!='')""")
    with patch.object(tel, "https", response), patch.object(speech, "_network", return_value=True):
        info = tel.detail(NAMES[0])["speech"]
        assert info["languages"] == ["en-US"] and info["history"][0]["text"] == "Тестовая фраза"
        assert info["usage"]["daily"] == info["usage"]["monthly"] == 3030
        assert info["history"][0]["created"] == frappe.db.get_value(speech.OP, {"call_log": NAMES[0]}, "creation")
        assert speech.request(NAMES[0], 1)["status"] == "completed"
        unknown = frappe.db.get_value(speech.OP, {"status": "unknown"}, "call_log")
        assert speech.request(unknown, 1)["status"] == "unknown"
        denied(lambda: speech.request(unknown, 1, language="en-US"), frappe.ValidationError)
        for job in frappe.get_all(speech.OP, pluck="name"):
            speech._step(job)
        assert not POSTS and fingerprint() == state["digest"]
    access()


def acl():
    assert fingerprint() == state["digest"]
    access()
    activities()
    for user in ("Guest", OTHER, USER):
        frappe.set_user(user)
        denied(lambda: speech.request(NAMES[0], 1, language="en-US"))
        denied(tel.config)
        if user == USER:
            info = tel.detail(NAMES[0])["speech"]
            assert not info["can_request"] and info["usage"] is None
            assert info["history"][0]["estimate"] is None and info["history"][0]["operation_id"] is None
    frappe.set_user("Administrator")
    assert not tel.detail(NAMES[1])["speech"]["can_request"]


def complete():
    with patch.object(tel, "https", response), patch.object(speech, "_network", return_value=True):
        for i in (0, 1):
            name = NAMES[i]
            rows = operations(name)
            assert rows[-1].status == "queued" and "en-US" in rows[-1].profile
            op = frappe.get_doc(speech.OP, rows[-1].name)
            assert op.queued_at and (op.previous_hash or None) == speech._text_hash(tel.call_doc(name))
            finish(name)
            assert tel.call_doc(name).saures_transcript == "Test phrase"
        assert POSTS == ["en-US", "en-US"]
        assert [row.transcript for row in operations(NAMES[0])] == ["Тестовая фраза", "Test phrase"]
        assert frappe.db.count(speech.OP) == 4


connect()
try:
    action = sys.argv[1]
    if action != "seed":
        state = json.loads(STATE.read_text())
        resume(state["tag"])
    {"seed": seed, "check": check, "acl": acl, "finish": complete}[action]()
    frappe.db.commit()
    print("PASS", action, TAG, NAMES[0], NAMES[1], flush=True)
finally:
    frappe.destroy()
