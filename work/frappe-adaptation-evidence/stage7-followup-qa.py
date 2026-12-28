"""Synthetic follow-up. In the evidence directory, pipe the following to the isolated bench:
sed '/^if __name__ == "__main__":/,$d' stage7-qa.py | cat - stage7-followup-qa.py
Only run in a fresh synthetic site with the owner guard enabled.
"""

POSTS = []


def response(host, path, method, headers, body, limit):
    if host == HOST:
        return transport(host, path, method, headers, body, limit)
    assert headers["Authorization"] == "Api-Key " + KEY
    if method == "POST":
        assert host == speech.STT and path == "/stt/v3/recognizeFileAsync"
        payload = json.loads(body)
        model = payload["recognitionModel"]
        assert model["model"] == "general"
        language, = model["languageRestriction"]["languageCode"]
        assert language in ("ru-RU", "en-US")
        assert b64decode(payload["content"]) in [wav(n) for n in range(6)]
        POSTS.append(language)
        if MODE == "timeout":
            raise TimeoutError
        return json.dumps(dict(id="synthetic-" + str(len(POSTS)))).encode()
    op = "synthetic-" + str(len(POSTS))
    if host == speech.OPERATIONS:
        assert path == "/operations/" + op
        return json.dumps(dict(id=op, done=True)).encode()
    assert host == speech.STT and path == "/stt/v3/getRecognition?operationId=" + op
    text = "Тестовая фраза" if POSTS[-1] == "ru-RU" else "Test phrase"
    return json.dumps(dict(result=dict(audioCursors={"finalIndex": "0"}, channelTag="1",
                           final=dict(alternatives=[dict(text=text)])))).encode()


def operations(name):
    return frappe.get_all(speech.OP, filters={"call_log": name}, order_by="creation asc",
                          fields=["name", "profile", "status", "transcript", "attempts"])


def finish(name):
    job, = [row.name for row in operations(name) if row.status == "queued"]
    speech._step(job)
    frappe.db.commit()
    assert frappe.db.get_value(speech.OP, job, "status") == "processing"
    speech._step(job)
    frappe.db.commit()
    assert frappe.db.get_value(speech.OP, job, "status") == "completed"


def profiles():
    name = NAMES[0]
    assert not POSTS
    denied(lambda: speech.request(name, 1, language="unsupported"), frappe.ValidationError)
    denied(lambda: speech.request(name, 0, language="ru-RU"), frappe.ValidationError)
    assert not operations(name)
    for language in ("ru-RU", "en-US"):
        for _ in range(2):
            speech.request(name, 1, language=language)
        if language == "en-US":
            assert tel.call_doc(name).saures_transcript == "Тестовая фраза"
        finish(name)
    assert POSTS == ["ru-RU", "en-US"]
    rows = operations(name)
    assert len(rows) == 2
    assert [row.transcript for row in rows] == ["Тестовая фраза", "Test phrase"]
    assert all(row.attempts == 1 and row.status == "completed" for row in rows)
    assert all(lang in row.profile for row, lang in zip(rows, POSTS))
    detail = tel.detail(name)
    assert detail["call"]["saures_transcript"] == "Test phrase"
    assert {row["text"] for row in detail["speech"]["history"]} == {"Тестовая фраза", "Test phrase"}
    assert detail["call"]["saures_cost"] == 3030
    assert not detail["speech"]["can_request"]
    for language in POSTS:
        speech.request(name, 1, language=language)
    assert len(operations(name)) == 2
    assert tel.detail(name)["call"]["saures_transcript"] == "Test phrase"


def cancellation():
    name = NAMES[1]
    count = len(POSTS)
    speech.request(name, 1, language="ru-RU")
    job, = operations(name)
    tel.save(dict(speech_enabled=0))
    frappe.db.commit()
    speech._step(job.name)
    frappe.db.commit()
    cancelled, = operations(name)
    assert cancelled.status == "cancelled" and not cancelled.attempts
    assert len(POSTS) == count and not tel.call_doc(name).saures_cost
    tel.save(dict(speech_enabled=1))
    assert len(POSTS) == count
    speech.request(name, 1, language="ru-RU")
    finish(name)
    assert len(POSTS) == count + 1
    assert sum(row.attempts for row in operations(name)) == 1


def uncertain():
    global MODE
    name = NAMES[4]
    count = len(POSTS)
    MODE = "timeout"
    speech.request(name, 1, language="ru-RU")
    job, = operations(name)
    speech._step(job.name)
    frappe.db.commit()
    MODE = "normal"
    assert len(POSTS) == count + 1 and operations(name)[0].status == "unknown"
    for lang in ("ru-RU", "en-US"):
        try:
            speech.request(name, 1, language=lang)
        except frappe.ValidationError:
            frappe.db.rollback()
        speech._step(job.name)
        assert len(operations(name)) == 1 and operations(name)[0].status == "unknown"
        assert len(POSTS) == count + 1
    assert tel.call_doc(name).saures_cost == 1515


def concurrent():
    name = NAMES[5]
    count = len(POSTS)
    results = race(lambda lang: speech.request(name, 1, language=lang)["status"], ["ru-RU", "en-US"])
    assert sorted(results) == ["queued", "rejected"]
    frappe.db.rollback()
    assert len(operations(name)) == 1
    assert tel.call_doc(name).saures_cost == 1515
    assert len(POSTS) == count


def corrupted_claim():
    # Deliberately simulate a torn synthetic claim after the concurrent reservation.
    name = NAMES[5]
    count = len(POSTS)
    job, = operations(name)
    assert job.status == "queued" and not job.attempts
    reserved = speech.detail(tel.call_doc(name))["usage"]
    frappe.db.set_value(speech.OP, job.name, "attempts", 1)
    frappe.db.commit()
    speech._step(job.name)
    frappe.db.commit()
    assert operations(name)[0].status == "unknown"
    assert tel.call_doc(name).saures_cost == 1515
    assert speech.detail(tel.call_doc(name))["usage"] == reserved
    assert len(POSTS) == count


def activities():
    refs = tel.call_doc(NAMES[2]).get_crm_references()
    assert set(refs) == {"CRM Lead", "CRM Deal"}
    linked = {}
    for name in (NAMES[2], NAMES[3]):
        if name == NAMES[3]:
            tel.link(name, CP, PERSON)
            for dt, target in refs.items():
                tel.link(name, dt, target)
        task = tel.callback(name)
        note = frappe.get_doc(dict(doctype="FCRM Note", title=TAG, content="QA")).insert()
        doc = tel.call_doc(name, lock=True)
        doc.link_with_reference_doc("FCRM Note", note.name)
        tel.save_call(doc)
        linked[name] = (str(task), note.name)
    frappe.db.commit()
    hook = frappe.get_hooks("override_whitelisted_methods")["crm.api.activities.get_activities"][-1]
    assert hook == "saures_crm.telephony.activities"
    frappe.set_user(USER)
    try:
        assert not frappe.has_permission(tel.CALL, "read", NAMES[3])
        assert frappe.has_permission(tel.CALL, "read", NAMES[2])
        for target in refs.values():
            frappe.local.response = frappe._dict()
            events, calls, notes, tasks, _ = frappe.get_attr(hook)(target)
            assert [row["name"] for row in calls] == [NAMES[2]]
            for name, (task, note) in linked.items():
                visible = name == NAMES[2]
                assert (note in {row["name"] for row in notes}) == visible
                assert (task in {str(row["name"]) for row in tasks}) == visible
                assert (note in str(events)) == visible
    finally:
        frappe.set_user("Administrator")


if __name__ == "__main__":
    connect()
    print("Synthetic follow-up", TAG, flush=True)
    failures = []
    try:
        with patch.object(tel, "https", response), patch.object(speech, "_network", return_value=True):
            run("settings", settings)
            run("sync", sync)
            run("links", links)
            run("recordings", recordings)
            tel.save(dict(daily_limit=100000, monthly_limit=100000, daily_count=20))
            frappe.db.commit()
            for label, test in (("TEL-30,61", activities), ("TEL-46,49,52", profiles),
                                ("TEL-45,49,60", cancellation), ("TEL-50,59", uncertain),
                                ("TEL-58", concurrent), ("TEL-50,59 damaged claim", corrupted_claim)):
                try:
                    run(label, test)
                except Exception as exc:
                    frappe.db.rollback()
                    failures.append(label)
                    print("FAIL", label, type(exc).__name__, flush=True)
                    for frame in traceback.extract_tb(exc.__traceback__):
                        print(Path(frame.filename).name, frame.lineno, frame.name, flush=True)
        print("Mock POSTs", len(POSTS), flush=True)
        if failures:
            raise SystemExit(1)
    finally:
        frappe.destroy()
