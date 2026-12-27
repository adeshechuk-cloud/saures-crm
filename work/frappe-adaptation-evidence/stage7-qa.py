"""Synthetic integration checks. Only in a new isolated QA project.
docker exec -i <QA backend> env/bin/python - < stage7-qa.py
The mocked transport never opens a socket. No credentials or audio in output.
"""
from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import io
import json
import os
from pathlib import Path
from secrets import token_hex
import sys
from threading import Barrier
import traceback
from unittest.mock import patch
from urllib.parse import parse_qs
from uuid import uuid4
import wave

import frappe
from saures_crm import dashboard, pipelines, speech, telephony as tel, westcall
from saures_crm.counterparty import api

SITE = "saures-test.localhost"
HOST = "pbx.example.invalid"
TAG = "tel" + token_hex(4)
TOKEN, KEY = token_hex(20), token_hex(20)
USER, OTHER = (TAG + suffix + "@example.test" for suffix in ("a", "b"))
NOW = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
TIME = NOW - timedelta(minutes=2)
PHONES = ["+7 (000) 000-00-01", "70000000002", "80000000003", "70000000004",
          "70000000005", "70000000006"]
IDENTIFIERS = [TAG + str(n) for n in range(6)]
NAMES = [tel._key(HOST, uid) for uid in IDENTIFIERS]
REQUESTS = []
MODE = "normal"
UPDATED = False
CP = api.CP


def connect():
    frappe.init(SITE, sites_path="sites")
    frappe.connect()
    assert frappe.conf.get("saures_catalog_test_mode") == 1
    assert frappe.conf.get("saures_local_owner") == os.environ["SAURES_OWNER"]
    assert frappe.conf.get("mute_emails") and frappe.conf.get("disable_scheduler")
    assert not tel.network()
    frappe.set_user("Administrator")


def wav(n):
    stream = io.BytesIO()
    with wave.open(stream, "wb") as audio:
        audio.setparams((1, 2, 8000, 0, "NONE", ""))
        audio.writeframes(bytes([n, 0]) * 8000)
    return stream.getvalue()


def transport(host, path, method, headers, body, limit):
    REQUESTS.append((host, method, path.split("?")[0]))
    if host == HOST:
        if method == "GET":
            if MODE == "missing":
                raise tel.ProviderError("Сервис недоступен")
            if MODE == "bad":
                return b"invalid"
            return wav(int(path.split("?")[0][-1]))
        assert path == "/sys/crm_api.wcgp" and method == "POST"
        fields = parse_qs(body.decode())
        assert fields["token"] == [TOKEN]
        if MODE == "auth":
            raise tel.ProviderError("Ошибка авторизации")
        if fields["cmd"] == ["accounts"]:
            return json.dumps([dict(name="agent", ext="701", realName="QA")]).encode()
        assert fields["cmd"] == ["history"] and fields["type"] == ["all"]
        assert fields["limit"] == ["100"]
        start, end = [datetime.strptime(fields[k][0], westcall.STAMP) for k in ("start", "end")]
        if MODE == "broken":
            return b'{"error":"bad"}'
        rows = [",".join(westcall.HEADER)]
        if start <= TIME <= end:
            for n, uid in enumerate(IDENTIFIERS):
                direction = ("in", "out", "missed", "in", "out", "in")[n]
                login = "agent" if n != 3 else "ivr"
                duration = ("20" if UPDATED else "15", "", "0", "1", "2", "3")[n]
                url = "" if n == 2 or (n == 0 and not UPDATED) else f"https://{HOST}/audio/{n}?key={TOKEN}"
                rows.append(",".join([uid, direction, PHONES[n], login, "70000000000",
                                      TIME.strftime(westcall.STAMP), "3", duration, url]))
            rows.append(rows[1])
        return "\n".join(rows).encode()
    assert host in (speech.STT, speech.OPERATIONS)
    assert headers["Authorization"] == "Api-Key " + KEY
    if method == "POST":
        assert path == "/stt/v3/recognizeFileAsync"
        payload = json.loads(body)
        assert payload["recognitionModel"]["model"] == "general"
        assert b64decode(payload["content"]) in [wav(n) for n in range(6)]
        if MODE == "timeout":
            raise TimeoutError
        return b'{"id":"synthetic-op"}'
    if host == speech.OPERATIONS:
        return b'{"id":"synthetic-op","done":true}'
    assert path == "/stt/v3/getRecognition?operationId=synthetic-op"
    return json.dumps(dict(result=dict(audioCursors={"finalIndex": "0"}, channelTag="1",
                           final=dict(alternatives=[dict(text="Тестовая фраза", startTimeMs="0",
                                                         endTimeMs="500")])))).encode()


def denied(fn, error=frappe.PermissionError):
    try:
        fn()
    except error:
        frappe.db.rollback()
        return
    raise AssertionError("Expected rejection")


def run(ids, fn):
    print("CHECK", ids, fn.__name__, flush=True)
    fn()
    frappe.db.commit()
    print("OK", ids, flush=True)


def settings():
    global MODE
    for user in (USER, OTHER):
        frappe.get_doc(dict(doctype="User", email=user, first_name=TAG, user_type="System User",
                            send_welcome_email=0, roles=[dict(role="Sales User")])).insert()
    assert not tel.config()["network"]
    cfg = tel.save(dict(host=HOST, west_confirmed=1, consent=1,
                        retention="Синтетический тест",
                        tariff_until=(NOW + timedelta(days=1)).date().isoformat(), daily_count=5,
                        daily_seconds=10, daily_limit=3030, monthly_limit=3030),
                   token=TOKEN, speech_key=KEY)
    assert cfg["west_status"] == cfg["speech_status"] == "unchecked"
    assert not cfg["auto"] and not cfg["auto_audio"] and not cfg["auto_task"]
    assert not REQUESTS
    assert not any(val in str(cfg) for val in (TOKEN, KEY))
    doc = tel.settings()
    assert doc.get_password("token") == TOKEN and doc.get_password("speech_key") == KEY
    rows = frappe.db.sql("SELECT password, encrypted FROM __Auth WHERE doctype=%s AND name=%s",
                         (tel.SETTINGS, doc.name))
    assert len(rows) == 2 and all(flag and value not in (TOKEN, KEY) for value, flag in rows)
    assert tel.check("speech")["speech_verified"] and not REQUESTS
    MODE = "auth"
    cfg = tel.check("west")
    assert cfg["west_status"] == "error" and not cfg["west_verified"]
    MODE = "normal"
    assert tel.check("west")["west_verified"]
    cfg = tel.save(dict(west_enabled=1, mapping={"agent": USER}, speech_enabled=1))
    assert cfg["west_status"] == "connected" and cfg["speech_status"] != "connected"
    assert tel.save(dict(west_enabled=0))["west_status"] == "disabled"
    assert tel.save(dict(west_enabled=1))["west_enabled"]
    assert not any(host == speech.STT for host, _, _ in REQUESTS)
    frappe.db.commit()
    denied(lambda: tel.save(dict(host=HOST + "/sys/crm_api.wcgp")), frappe.ValidationError)


def party(phone, index):
    return api.create_counterparty(dict(display_name=TAG + str(index), kind="Физлицо",
                                        legal_name="", inn="", kpp="", ogrn="", city="",
                                        phone=phone, email=""), request_id=str(uuid4()),
                                   confirm_duplicates=1)["name"]


def sync():
    global PERSON, MODE, UPDATED
    PERSON = party("80000000001", 1)
    party(PHONES[2], 2)
    party("+70000000003", 3)
    frappe.db.commit()
    with patch.object(tel, "utc_now", return_value=NOW - timedelta(seconds=20)):
        assert not tel.sync(period="new")["error"]
    assert not frappe.db.count(tel.CALL, {"saures_uid": ["in", IDENTIFIERS]})
    frappe.db.commit()
    today = TIME.date().isoformat()
    MODE = "broken"
    with patch.object(tel, "utc_now", return_value=NOW):
        cfg = tel.sync(period="date", start=today, end=today)
    assert cfg["error"] and cfg["cursor"] and not cfg["last_sync"]
    frappe.db.commit()
    MODE = "normal"
    with patch.object(tel, "utc_now", return_value=NOW + timedelta(seconds=10)):
        assert not tel.sync()["error"]
    records = [tel.call_doc(name) for name in NAMES]
    assert records[0].type == "Incoming" and records[1].type == "Outgoing"
    assert records[2].saures_result == "missed" and not records[2].saures_task
    assert records[0].start_time == tel.site_time(TIME)
    assert records[0].saures_duration == "15" and records[2].saures_duration == "0"
    assert not records[1].saures_duration
    assert records[0].saures_employee == USER and records[0].saures_extension == "701"
    assert not records[3].saures_employee
    assert records[0].saures_counterparty == PERSON
    assert records[1].saures_match == "unknown" and not records[1].saures_counterparty
    assert records[2].saures_match == "ambiguous" and not records[2].saures_counterparty
    assert not records[0].saures_record and records[1].saures_record
    assert not any(r.saures_audio for r in records)
    frappe.db.commit()
    denied(lambda: tel.sync(), frappe.ValidationError)
    UPDATED = True
    with patch.object(tel, "utc_now", return_value=NOW + timedelta(seconds=20)):
        assert not tel.sync(period="date", start=today, end=today)["error"]
    assert tel.call_doc(NAMES[0]).saures_duration == "20" and tel.call_doc(NAMES[0]).saures_record
    assert frappe.db.count(tel.CALL, {"saures_uid": ["in", IDENTIFIERS]}) == len(NAMES)


def links():
    name = NAMES[2]
    tel.link(name, CP, PERSON)
    tel.link(name, CP, "")
    assert not tel.call_doc(name).saures_counterparty
    tel.link(name, CP, PERSON)
    for dt, create in (("CRM Lead", api.create_lead), ("CRM Deal", api.create_deal)):
        pipeline = pipelines.default_pipeline(dt)
        args = dict(counterparty=PERSON, status=pipelines.first_stage(dt, pipeline),
                    pipeline=pipeline, request_id=str(uuid4()))
        if dt == "CRM Lead":
            args["first_name"] = TAG
        target = create(**args)["name"]
        tel.link(name, dt, target)
        assert [row.name for row in tel.history(dt, target)] == [name]
    assert {row.name for row in api.get_counterparty(PERSON)["calls"]} == {NAMES[0], name}
    task = tel.callback(name)
    assert isinstance(task, str) and task == tel.callback(name)
    assert frappe.db.count("CRM Task", {"name": task}) == 1
    assert not frappe.get_doc("CRM Task", task).due_date
    assert not tel.detail(name)["call"]["saures_handled"]
    assert tel.handled(name)["call"]["saures_handled"]
    assert tel.comment(name, "Синтетическая проверка")["comments"]


def recordings():
    global MODE
    MODE = "missing"
    assert tel.download(NAMES[0])["call"]["saures_audio_error"]
    MODE = "bad"
    assert not tel.download(NAMES[0])["call"]["saures_audio"]
    MODE = "normal"
    for n in (0, 1, 3, 4, 5):
        row = tel.download(NAMES[n])["call"]
        assert row["saures_sha"] == sha256(wav(n)).hexdigest()
        item = frappe.get_doc("File", row["saures_audio"])
        assert item.is_private and item.file_url.startswith("/private/files/")
        assert Path(item.get_full_path()).read_bytes() != wav(n)
        assert tel.audio(NAMES[n]).get_data() == wav(n)
    before = len(REQUESTS)
    tel.download(NAMES[0])
    assert len(REQUESTS) == before
    frappe.db.commit()
    denied(lambda: westcall.wav(b"x" * (westcall.MAX_AUDIO + 1)), ValueError)
    denied(lambda: westcall.recording(transport, HOST, "https://127.0.0.1/audio/0"), ValueError)


def race(fn, args):
    barrier = Barrier(len(args))
    def one(arg):
        connect()
        try:
            barrier.wait(10)
            result = fn(arg)
            frappe.db.commit()
            return result
        except frappe.ValidationError:
            frappe.db.rollback()
            return "rejected"
        finally:
            frappe.destroy()
    with ThreadPoolExecutor(len(args)) as pool:
        return list(pool.map(one, args))


def concurrent_sync():
    with patch.object(tel, "utc_now", return_value=NOW + timedelta(seconds=40)):
        today = TIME.date().isoformat()
        results = race(lambda _: tel.sync(period="date", start=today, end=today)["error"], [0, 1])
    assert results.count("rejected") == 1 and not any(v for v in results if v != "rejected")
    assert frappe.db.count(tel.CALL, {"saures_uid": ["in", IDENTIFIERS]}) == len(NAMES)


def queue():
    global MODE
    assert speech.detail(tel.call_doc(NAMES[0]))["estimate"] == 1515
    assert not speech.detail(tel.call_doc(NAMES[0]))["can_request"]
    denied(lambda: speech.request(NAMES[0], 1), frappe.ValidationError)
    with patch.object(speech, "_network", return_value=True):
        assert speech.request(NAMES[0], 1)["status"] == "queued"
        assert speech.request(NAMES[0], 1)["status"] == "queued"
        frappe.db.commit()
        job = frappe.db.get_value(speech.OP, {"call_log": NAMES[0]}, "name")
        speech._step(job)
        frappe.db.commit()
        assert frappe.db.get_value(speech.OP, job, "status") == "processing"
        speech._step(job)
        frappe.db.commit()
        assert tel.detail(NAMES[0])["call"]["saures_transcript"] == "Тестовая фраза"
        assert speech.request(NAMES[0], 1)["status"] == "completed"
        frappe.db.commit()
        results = race(lambda name: speech.request(name, 1)["status"], NAMES[3:5])
        assert sorted(results) == ["blocked", "queued"]
        frappe.db.rollback()
        winner = NAMES[3 + results.index("queued")]
        job = frappe.db.get_value(speech.OP, {"call_log": winner}, "name")
        MODE = "timeout"
        speech._step(job)
        frappe.db.commit()
        assert frappe.db.get_value(speech.OP, job, "status") == "unknown"
        speech._step(job)
        assert speech.request(winner, 1)["status"] == "unknown"
        assert speech.request(NAMES[5], 1)["status"] == "blocked"
        assert speech.detail(tel.call_doc(winner))["usage"]["daily"] >= 3030
        assert sum(host == speech.STT and method == "POST" for host, method, _ in REQUESTS) == 2
        MODE = "normal"


def limits():
    with patch.object(speech, "_network", return_value=True):
        for limit in ("daily_limit", "monthly_limit", "daily_count", "daily_seconds"):
            limits = dict(daily_limit=100000, monthly_limit=100000, daily_count=100, daily_seconds=100)
            limits[limit] = 1
            tel.save(limits)
            assert speech.request(NAMES[5], 1)["status"] == "blocked"
            assert not frappe.db.exists(speech.OP, {"call_log": NAMES[5]})
            frappe.db.rollback()
        tel.save(dict(min_seconds=2))
        denied(lambda: speech.request(NAMES[5], 1), frappe.ValidationError)


def access():
    from werkzeug.wrappers import Request

    file_id = tel.call_doc(NAMES[0]).saures_audio
    for user in ("Guest", OTHER):
        frappe.set_user(user)
        denied(tel.config)
        denied(lambda: tel.detail(NAMES[0]))
        denied(lambda: tel.audio(NAMES[0]))
    frappe.set_user(USER)
    assert tel.detail(NAMES[0])["call"]["saures_uid"] == IDENTIFIERS[0]
    assert tel.audio(NAMES[0]).get_data() == wav(0)
    assert not frappe.get_list("File", filters={"name": file_id}, pluck="name")
    request = Request.from_values(headers={"Range": "bytes=8-31"})
    with patch.object(frappe.local, "request", request, create=True):
        response = tel.audio(NAMES[0])
        assert response.status_code == 206 and response.get_data() == wav(0)[8:32]
    denied(lambda: tel.audio(NAMES[3]))
    denied(lambda: tel.save({"auto": 1}))
    frappe.set_user("Administrator")
    assert not any(v in str(tel.detail(NAMES[0])) for v in (TOKEN, KEY))
    assert not any(v in str(tel.config()) for v in (TOKEN, KEY))


def network_guards():
    import ssl
    import subprocess
    import tempfile
    from threading import Thread
    from saures_crm import mail_transport as transport

    denied(lambda: tel.https(speech.STT, "/", "GET", {}, None, 100), tel.ProviderError)
    for ip in ("127.0.0.1", "10.0.0.1", "169.254.169.254", "::1", "fc00::1", "::ffff:127.0.0.1"):
        answers = [(2, 1, 6, "", (host, 443)) for host in ("1.1.1.1", ip)]
        with patch.object(transport.socket, "getaddrinfo", return_value=answers):
            denied(lambda: transport.public_endpoint(HOST, 443), transport.MailError)
    with tempfile.TemporaryDirectory() as root, transport.socket.socket() as server:
        cert, key = root + "/cert", root + "/key"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=" + HOST, "-out", cert, "-keyout", key],
                       capture_output=True, check=True)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        server.bind(("127.0.0.1", 0))
        server.listen()
        server.settimeout(5)

        def peer():
            sock, _ = server.accept()
            with sock:
                try:
                    ctx.wrap_socket(sock, server_side=True).close()
                except ssl.SSLError:
                    pass

        worker = Thread(target=peer)
        worker.start()
        with patch.object(transport, "endpoint", return_value=server.getsockname()):
            denied(lambda: transport._connect(HOST, 443, 5), ssl.SSLCertVerificationError)
        worker.join(5)
        assert not worker.is_alive()


def metrics():
    today = tel.site_time(TIME).date().isoformat()
    result = dashboard.get_dashboard(today, today, include_users=True)["telephony"]
    assert result["incoming"] >= 4 and result["outgoing"] >= 2 and result["missed"] >= 1
    assert result["completed"] >= 1 and result["estimated"] >= 3030
    assert result["employees"][USER] == 5


def resume(tag):
    global TAG, IDENTIFIERS, NAMES, PERSON, USER, OTHER, TIME, TOKEN, KEY, UPDATED
    TAG = tag
    IDENTIFIERS = [TAG + str(n) for n in range(6)]
    NAMES = [tel._key(HOST, uid) for uid in IDENTIFIERS]
    PERSON = tel.call_doc(NAMES[0]).saures_counterparty
    USER, OTHER = (TAG + suffix + "@example.test" for suffix in ("a", "b"))
    stamp = tel.call_doc(NAMES[0]).start_time.replace(tzinfo=tel.ZoneInfo(tel.get_system_timezone()))
    TIME = stamp.astimezone(timezone.utc).replace(tzinfo=None)
    TOKEN, KEY = [tel.settings().get_password(k) for k in ("token", "speech_key")]
    UPDATED = True


if __name__ == "__main__":
    connect()
    if len(sys.argv) > 1:
        resume(sys.argv[1])
    print("Synthetic QA", TAG, flush=True)
    try:
        run("65-66", network_guards)
        with patch.object(tel, "https", transport):
            if len(sys.argv) == 1:
                run("02-08,41-42,44,60,63", settings)
                run("09-16,18-24,31", sync)
                run("17", concurrent_sync)
            if not tel.call_doc(NAMES[2]).saures_task:
                run("25-30", links)
            if not tel.call_doc(NAMES[0]).saures_audio:
                run("32-35,38,66", recordings)
            if not tel.call_doc(NAMES[0]).saures_speech_status:
                run("43,45-46,48-50,53-54,58-59", queue)
                run("54-57", limits)
            run("61-63,67", access)
            run("70", metrics)
        print("Browser sample", NAMES[0], flush=True)
    except Exception as exc:
        frappe.db.rollback()
        print("FAIL", type(exc).__name__, flush=True)
        for frame in traceback.extract_tb(exc.__traceback__):
            print(Path(frame.filename).name, frame.lineno, frame.name, flush=True)
        raise SystemExit(1) from None
    finally:
        frappe.destroy()
