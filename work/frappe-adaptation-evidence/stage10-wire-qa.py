"""Offline qualification only. Load the synthetic fixtures from stage10-journal-qa.py."""
from email.message import EmailMessage
from email.policy import SMTP
from http.client import HTTPSConnection
import imaplib
import json
from pathlib import Path
import smtplib
from urllib.parse import urlencode

from saures_crm.qualification_wire import Wire


class Capture:
    def __init__(self, replies=b""):
        self.data = bytearray()
        self.replies = BytesIO(replies)

    def sendall(self, data):
        self.data.extend(data)

    def recv(self, size):
        return self.replies.read(size)

    def makefile(self, *args):
        return self.replies

    def close(self):
        pass


def smtp_frame(item):
    rule = item.rule
    message = EmailMessage(policy=SMTP)
    message["From"] = rule.account
    message["To"] = rule.peer
    message["Subject"] = "SAURES synthetic"
    message["Message-ID"] = f"<{rule.event}@example.invalid>"
    message.set_content(item.payload.decode(), cte="quoted-printable")
    sock = Capture(b"250 OK\r\n250 OK\r\n354 Data\r\n250 OK\r\n")
    client = smtplib.SMTP(local_hostname="localhost")
    client.sock = sock
    assert client.mail(rule.account)[0] == 250
    assert client.rcpt(rule.peer)[0] == 250
    assert client.data(message.as_bytes())[0] == 250
    return bytes(sock.data)


def imap_frame(item):
    from saures_crm import mail_receive
    sample = item.payload
    size = str(len(sample)).encode()
    sock = Capture(b"* OK IMAP4rev1\r\n* CAPABILITY IMAP4rev1\r\nC0 OK done\r\n"
                   b"* 1 EXISTS\r\n* OK [UIDVALIDITY 4] valid\r\nC1 OK [READ-ONLY] ready\r\n"
                   b"* 1 FETCH (UID 1 RFC822.SIZE " + size + b")\r\nC2 OK done\r\n"
                   b"* 1 FETCH (UID 1 BODY[] {" + size + b"}\r\n" + sample + b")\r\nC3 OK done\r\n")

    class Client(imaplib.IMAP4):
        def _create_socket(self, timeout):
            return sock

    with patch.object(imaplib, "Int2AP", return_value=b"C"):
        client = Client()
    sock.data.clear()
    client.state = "AUTH"
    assert client.select("INBOX", readonly=True)[0] == "OK"
    validity = client.response("UIDVALIDITY")[1][0].decode()
    assert mail_receive.fetch(client, 1) == sample
    return bytes(sock.data), validity


def https_frame(item):
    rule = item.rule
    channel, action = rule.action.split(".")
    token = rule.account + ":SAURES_OFFLINE_FIXTURE"
    headers, body = {}, None
    if channel == "Telegram":
        target = "/bot" + token + item.route
        if action == "download":
            target = f"/file/bot{token}/{rule.event}/{rule.filename}"
        elif action == "upload":
            body, content_type = bots.encode_multipart_formdata(
                dict(chat_id=rule.peer, document=(rule.filename, item.payload, "text/plain")),
                boundary="saures-" + rule.digest[:32])
            headers = {"Content-Type": content_type}
        else:
            headers = {"Content-Type": "application/json"}
            body = (b'{"limit": 1, "timeout": 0, "allowed_updates": ["message", "edited_message"]}'
                    if action == "receive" else json.dumps(
                        dict(chat_id=int(rule.peer), text=item.payload.decode())).encode())
    elif channel == "MAX":
        if action == "download":
            target = f"/file/{rule.event}/{rule.filename}"
        elif action == "upload":
            target = f"/api/upload.do?sig={rule.event}"
            body, content_type = bots.encode_multipart_formdata(
                dict(data=(rule.filename, item.payload, "application/octet-stream")),
                boundary="saures-" + rule.digest[:32])
            headers = {"Content-Type": content_type}
        else:
            headers = {"Content-Type": "application/json", "Authorization": token}
            if action == "send":
                target = f"/messages?chat_id={rule.peer}"
                body = json.dumps(dict(text=item.payload.decode())).encode()
            else:
                target = "/updates?limit=1&timeout=0&types=message_created%2Cmessage_edited"
    elif channel == "WestCall":
        if action == "history":
            target = "/sys/crm_api.wcgp"
            headers = {"Content-Type": "application/x-www-form-urlencoded"}
            start, end = rule.history
            body = urlencode(dict(cmd="history", token=token, start=start.strftime("%Y%m%dT%H%M%SZ"),
                                  end=end.strftime("%Y%m%dT%H%M%SZ"), type="all", limit=1)).encode()
        else:
            target = "/recording/" + rule.event
    else:
        headers = {"Authorization": "Api-Key " + token, "Content-Type": "application/json",
                   "x-data-logging-enabled": "false"}
        if action == "submit":
            target = "/stt/v3/recognizeFileAsync"
            body = speech._payload(item.payload)
        elif action == "poll":
            target = "/operations/" + item.provider_id
        else:
            target = "/stt/v3/getRecognition?operationId=" + item.provider_id
    client = HTTPSConnection(rule.host, rule.port)
    client.auto_open = False
    client.sock = Capture()
    client.request(item.method, target, body, headers)
    return bytes(client.sock.data)


def frame(item):
    rule = item.rule
    validity = ""
    if rule.action == "Email.send":
        data = smtp_frame(item)
    elif rule.action == "Email.receive":
        data, validity = imap_frame(item)
    else:
        data = https_frame(item)
    return Wire(rule.host, rule.port, rule.account, data, validity)


def configure(pin):
    # Test fixture provisioning only, in a separate process, on a fresh isolated site.
    path = Path(frappe.get_site_path("site_config.json"))
    conf = json.loads(path.read_text())
    assert conf["saures_qualification"] == 1 and conf["saures_local_owner"] == os.environ["SAURES_OWNER"]
    if pin:
        conf["saures_simulator_approval"] = pin
    else:
        conf.pop("saures_simulator_approval", None)
    tmp = path.with_suffix(".offline-test")
    with tmp.open("x") as target:
        os.chmod(tmp, 0o600)
        json.dump(conf, target)
    tmp.replace(path)


def exercise(plan_id, plan, items):
    calls = []
    negatives = 0
    initial = len(journal.results(plan_id))
    for item in items:
        wire = frame(item)

        def simulator(received):
            assert received is wire
            assert received.data == wire.data
            calls.append(item.rule.action)
            return reply(item)

        variants = [replace(wire, host="other.example.invalid"), replace(wire, port=444),
                    replace(wire, account="other"), replace(wire, data=wire.data + wire.data),
                    replace(wire, data=wire.data[:-1]), replace(wire, data=bytearray(wire.data))]
        if item.rule.action == "Email.send":
            changes = [(b"rcpt to:", b"rcpt to:<c@example.invalid>\r\nrcpt to:"),
                       (b"mail from:", b"mail from:<x@example.invalid>\r\nmail from:"),
                       (b"To: ", b"Bcc: x@example.invalid\r\nTo: "), (b"synthetic", b"modified"),
                       (b"data\r\n", b"data\r\n.\r\n")]
        elif item.rule.action == "Email.receive":
            variants.append(replace(wire, uidvalidity="5"))
            changes = [(b"EXAMINE", b"SELECT"), (b"INBOX", b"Other"), (b"FETCH 1 ", b"FETCH 1:* "),
                       (b"FETCH 1 ", b"FETCH 2 "), (b"BODY.PEEK", b"BODY"), (b"UID FETCH", b"UID SEARCH")]
        else:
            changes = [(b"Host: ", b"Host: other.invalid\r\nHost: "), (b"HTTP/1.1", b"HTTP/1.0"),
                       (b"Host: ", b"Transfer-Encoding: chunked\r\nHost: "),
                       (b"Accept-Encoding:", b"Authorization: other\r\nAccept-Encoding:"),
                       (b"Content-Length: ", b"Content-Length: 0\r\nContent-Length: "),
                       (b"limit=1", b"limit=50"), (b'"limit": 1', b'"limit": 50'),
                       (b"1002", b"9999"), (b"test-operation", b"other-operation"),
                       (b"false", b"true"), (b"SAURES synthetic", b"SAURES modified"),
                       (b"cmd=history", b"cmd=accounts"), (b"uid-1", b"uid-2"),
                       (b"start=", b"start=0"), (b"SAURES-reply.txt", b"other.txt")]
        variants.extend(replace(wire, data=wire.data.replace(a, b, 1)) for a, b in changes if a in wire.data)
        before = len(calls)
        for bad in variants:
            denied(lambda: journal.simulate(plan_id, plan, item, bad, simulator))
            negatives += 1
        assert len(calls) == before
        assert len(journal.results(plan_id)) == initial + before
        assert journal.simulate(plan_id, plan, item, wire, simulator) == "confirmed"
        row = journal.results(plan_id)[-1]
        assert row.request_hash == journal._digest([journal.asdict(item.rule), item.method, item.route,
                                                    item.provider_id, sha256(wire.data).hexdigest()])
    print("PASS", len(calls), "single dispatches,", negatives, "denials before reservation")


def main():
    connect()
    mode, stamp = sys.argv[1:3]
    plan, items = fixtures(datetime.fromisoformat(stamp))
    plan_id = "offline-wire"
    if mode in ("crash", "after-crash", "pin-crash"):
        plan_id = "wire-crash"
        item = replace(items[12], operation="wire-crash")
        plan = replace(plan, rules=(item.rule,))
    elif mode in ("legacy", "pin-legacy"):
        plan_id = "renamed-legacy"
        plan = replace(plan, rules=tuple(i.rule for i in items[12:]))
        item = items[13]
    else:
        item = items[0]
    pin = journal.approval_digest(plan_id, plan)
    if mode in ("pin", "pin-crash", "pin-legacy"):
        configure(pin)
        print("Provisioned synthetic plan", plan_id)
        return
    if mode == "revoke":
        configure(None)
        return
    wire = frame(item)
    calls = []

    def simulator(received):
        calls.append(received)
        return reply(item)

    if mode in ("unapproved", "revoked"):
        denied(lambda: journal.simulate(plan_id, plan, item, wire, simulator))
        assert not calls
        print("PASS missing approval")
    elif mode == "first":
        for candidate in (replace(plan, budget=3000), replace(plan, rules=plan.rules[:-1]),
                          replace(plan, expires=plan.expires - timedelta(seconds=1))):
            denied(lambda: journal.simulate(plan_id, candidate, item, wire, simulator))
        denied(lambda: journal.simulate("another-plan", plan, item, wire, simulator))
        assert not calls and not journal.results(plan_id)
        assert pin == journal.approval_digest(plan_id, replace(plan, rules=plan.rules[::-1]))
        exercise(plan_id, plan, items[:13])
    elif mode == "second":
        rows = journal.results(plan_id)
        assert len(rows) == 13 and sum(row.reserved for row in rows) == 1515
        denied(lambda: journal.simulate(plan_id, plan, item, wire, simulator))
        denied(lambda: journal.simulate(plan_id, plan, items[14], frame(items[14]), simulator))
        wrong = replace(items[13], provider_id="wrong-id")
        denied(lambda: journal.simulate(plan_id, plan, wrong, frame(wrong), simulator))
        assert not calls
        exercise(plan_id, plan, items[13:])
        assert len(journal.results(plan_id)) == 15
        print("PASS persisted budget, no replay, ordered recognition")
    elif mode == "legacy":
        # Reproduce a confirmed historical row using the pre-wire fingerprint.
        old = frappe.new_doc(journal.JOURNAL)
        old.update(dict(plan_id=journal._plan_key("legacy"), plan_hash=journal._fingerprint(
            plan, journal.limits.validate_plan(plan)), action="SpeechKit.submit",
            operation=journal._digest("legacy-submit"), request_hash=journal._digest("legacy-request"),
            budget=plan.budget, reserved=1515, status="confirmed",
            provider_id_hash=journal._digest("test-operation"), response_hash=journal._digest("legacy")))
        journal._save(old)
        poll = replace(items[13], operation="legacy-poll")
        denied(lambda: journal.simulate(plan_id, plan, poll, frame(poll), simulator))
        assert not calls and len(journal.results("legacy")) == 1 and not journal.results(plan_id)
        print("PASS legacy reservation cannot authorize a poll or reset by renaming")
    elif mode == "flags":
        path = Path(frappe.get_site_path("site_config.json"))
        original = path.read_text()
        # Test the parser with in-memory snapshots only. No flags are enabled on disk.
        from unittest.mock import mock_open
        for changes in (dict(saures_messenger_network=1), dict(saures_telephony_network=1),
                        dict(saures_messenger_scheduler=1), dict(disable_scheduler=0),
                        dict(saures_local_owner="other"), dict(saures_simulator_approval="wrong")):
            snapshot = json.dumps({**json.loads(original), **changes})
            with patch("builtins.open", mock_open(read_data=snapshot)):
                denied(lambda: journal._check_approval(pin))
        duplicate = original[:-1] + ', "saures_simulator_approval": "' + pin + '"}'
        with patch("builtins.open", mock_open(read_data=duplicate)):
            denied(lambda: journal._check_approval(pin))
        print("PASS seven unsafe snapshots denied")
    elif mode == "crash":
        def lost(received):
            assert received == wire and journal.results(plan_id)[0].status == "unknown"
            os._exit(73)
        journal.simulate(plan_id, plan, item, wire, lost)
    elif mode == "after-crash":
        rows = journal.results(plan_id)
        assert len(rows) == 1 and rows[0].status == "unknown" and rows[0].reserved == 1515
        denied(lambda: journal.simulate(plan_id, plan, item, wire, simulator))
        assert not calls
        print("PASS unknown persisted, reserve 1515")
    else:
        raise ValueError("unknown mode")
    assert not frappe.db.count("Email Queue")


with patch.object(mail_transport, "public_endpoint", side_effect=AssertionError("DNS prohibited")) as dns:
    main()
    dns.assert_not_called()
frappe.destroy()
