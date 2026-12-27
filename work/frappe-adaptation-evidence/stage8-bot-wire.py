"""Exercise the actual SDK, multipart encoding and HTTP parser with local socket pairs only."""
from pathlib import Path

if __name__ == "__main__":
    print(Path(__file__).with_name("stage8-bot-probe.py").read_text().split('if __name__ == "__main__":', 1)[0])
    print(Path(__file__).read_text().split("# Container fixture\n", 1)[1])
    raise SystemExit(0)

# Container fixture
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler
import json
import socket
from threading import Thread
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

PEER = "4294967301"
NONCE = "fixture"
RAW = b"SAURES fixture\n"
REPLY = b"SAURES reply fixture\n"
TG = "890:" + "a" * 24
MAX = "synthetic-token-for-test"
UPLOAD = "https://fu.oneme.ru/api/upload.do?sig=fixture"
CDN = "https://media.example.test/file.txt?sig=fixture"
TG_BOT = dict(id=890, is_bot=True, first_name="Bot")
TG_DOC = dict(file_id="file_id", file_unique_id="unique", file_size=len(RAW),
              file_name="SAURES-fixture.txt", mime_type="text/plain")
TG_MSG = dict(message_id=7, date=1700000000, chat=dict(type="private", id=int(PEER)),
              document=TG_DOC, **{"from": dict(id=int(PEER), first_name="Test", is_bot=False)})
MAX_BOT = dict(user_id=891, is_bot=True, first_name="Bot")
MAX_MSG = dict(recipient=dict(chat_type="dialog", chat_id=int(PEER)),
               sender=dict(user_id=456, first_name="Test", is_bot=False), timestamp=1700000000000,
               body=dict(mid="mid.7", seq=7, attachments=[
                   dict(type="file", filename="SAURES-fixture.txt", size=len(RAW),
                        payload=dict(url=CDN, token="fixture"))]))


def parts(headers, raw):
    message = BytesParser(policy=policy.default).parsebytes(
        b"Content-Type: " + headers["Content-Type"].encode() + b"\r\n\r\n" + raw)
    return {item.get_param("name", header="content-disposition"): item for item in message.iter_parts()}


def response(method, host, path, headers, raw):
    route = urlsplit(path)
    name = route.path.rsplit("/", 1)[-1]
    calls.append(name)
    assert headers["Host"] == host
    if host == bots.HOSTS["Telegram"]:
        assert not headers.get("Authorization")
        if method == "GET":
            assert path == f"/file/bot{TG}/documents/fixture.txt"
            return RAW
        assert method == "POST" and path == f"/bot{TG}/{name}"
        if name == "getMe":
            data = TG_BOT
        elif name == "getUpdates":
            data = [dict(update_id=1, message=TG_MSG)]
        elif name == "getFile":
            assert json.loads(raw)["file_id"] == TG_DOC["file_id"]
            data = dict(TG_DOC, file_path="documents/fixture.txt")
            if mode == "wrong_file":
                data["file_id"] = "other"
        else:
            assert name == "sendDocument"
            fields = parts(headers, raw)
            doc = fields["document"]
            assert doc.get_filename() == "reply-fixture.txt" and doc.get_payload(decode=True) == REPLY
            assert fields["chat_id"].get_content() == PEER
            assert json.loads(fields["reply_parameters"].get_content())["message_id"] == 7
            assert fields["caption"].get_content() == "SAURES attachment check"
            data = dict(TG_MSG, message_id=8, document=dict(TG_DOC, file_id="outgoing",
                        file_unique_id="outgoing_unique", file_name="reply-fixture.txt",
                        file_size=len(REPLY)), **{"from": TG_BOT})
            if mode == "missing_document":
                del data["document"]
            if mode == "wrong_document":
                data["document"]["file_size"] = 1
            if mode == "zero_id":
                data["message_id"] = 0
            if mode == "wrong_chat":
                data["chat"] = dict(type="group", id=int(PEER))
        return dict(ok=True, result=data)
    if host == bots.HOSTS["MAX"]:
        assert headers["Authorization"] == MAX
        if name == "me":
            assert method == "GET"
            return MAX_BOT
        if name == "updates":
            assert method == "GET"
            return dict(marker=8, updates=[dict(update_type="message_created", message=MAX_MSG)])
        if name == "uploads":
            assert method == "POST" and parse_qs(route.query) == {"type": ["file"]}
            if mode == "wrong_upload_host":
                return dict(url=CDN)
            if mode == "wrong_upload_path":
                return dict(url=UPLOAD.replace("upload.do", "other.do"))
            return dict(url=UPLOAD)
        assert method == "POST" and name == "messages" and parse_qs(route.query) == {"chat_id": [PEER]}
        data = json.loads(raw)
        assert data["attachments"][0]["payload"]["token"] == "upload-token"
        assert data["link"]["mid"] == "mid.7"
        if mode == "busy" or (mode == "ready" and calls.count("messages") == 1):
            return 400, dict(code="attachment.not.ready")
        if mode == "other_error":
            return 400, dict(code="other")
        if mode == "lost":
            return None
        body = dict(mid="mid.8", seq=8, text=data["text"])
        if mode != "missing_document":
            body["attachments"] = [dict(type="file", filename="reply-fixture.txt", size=len(REPLY),
                                        payload=dict(url=CDN, token="upload-token"))]
        return dict(message=dict(MAX_MSG, sender=MAX_BOT, body=body))
    assert not headers.get("Authorization")
    if method == "GET":
        assert "https://" + host + path == CDN
        return RAW
    assert "https://" + host + path == UPLOAD
    if mode == "expired_upload":
        return 403, dict(code="expired")
    doc = parts(headers, raw)["data"]
    assert doc.get_filename() == "reply-fixture.txt" and doc.get_payload(decode=True) == REPLY
    return dict(token="upload-token")


class Handler(BaseHTTPRequestHandler):
    def handle_request(self):
        try:
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            result = response(self.command, self.server, self.path, self.headers, raw)
            if result is None:
                return
            status, data = result if isinstance(result, tuple) else (200, result)
            body = data if isinstance(data, bytes) else json.dumps(data).encode()
            self.send_response_only(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except Exception as exc:
            errors.append(type(exc).__name__)

    do_GET = do_POST = handle_request

    def log_message(self, *args):
        pass


def connect(host, port, timeout):
    assert port == 443
    client, server = socket.socketpair()
    client.settimeout(timeout)

    def serve():
        with server:
            Handler(server, ("local", 0), host)

    worker = Thread(target=serve)
    worker.start()
    workers.append(worker)
    return client


def run_case(channel, scenario, expected, success, peer=PEER):
    global mode, calls
    mode, calls = scenario, []
    try:
        if channel == "Telegram":
            probe(channel, TG, peer, peer, NONCE, expected_bot="99" if mode == "wrong_bot" else "890")
        else:
            hosts = [] if scenario == "unapproved_download" else ["media.example.test"]
            probe(channel, MAX, peer, "456", NONCE, hosts, expected_bot="891")
    except (ValueError, bots.Failure, frappe.ValidationError) as exc:
        if success:
            raise
        if mode == "expired_upload":
            assert isinstance(exc, bots.Failure) and not exc.revoked and exc.rejected
    else:
        assert success
    for worker in workers:
        worker.join(timeout=3)
    assert not errors and calls == expected, (errors, calls, expected)
    print("PASS", channel, scenario, flush=True)


errors, workers = [], []
telegram = ["getMe", "getUpdates", "getFile", "fixture.txt"]
maximum = ["me", "updates", "file.txt", "uploads", "upload.do", "messages"]
with patch.object(bots.mail_transport, "_connect", connect):
    run_case("Telegram", "ok", telegram + ["sendDocument"], True)
    run_case("Telegram", "wrong_file", telegram[:3], False)
    run_case("Telegram", "wrong_chat", telegram + ["sendDocument"], False)
    run_case("Telegram", "zero_id", telegram + ["sendDocument"], False)
    run_case("Telegram", "missing_document", telegram + ["sendDocument"], False)
    run_case("Telegram", "wrong_document", telegram + ["sendDocument"], False)
    run_case("Telegram", "wrong_bot", telegram[:1], False)
    run_case("Telegram", "other_peer", telegram[:2], False, "99")
    run_case("MAX", "ok", maximum, True)
    run_case("MAX", "ready", maximum + ["messages"], True)
    run_case("MAX", "busy", maximum + ["messages"], False)
    run_case("MAX", "other_error", maximum, False)
    run_case("MAX", "lost", maximum, False)
    run_case("MAX", "other_peer", maximum[:2], False, "99")
    run_case("MAX", "unapproved_download", maximum[:2], False)
    run_case("MAX", "wrong_upload_host", maximum[:4], False)
    run_case("MAX", "wrong_upload_path", maximum[:4], False)
    run_case("MAX", "expired_upload", maximum[:5], False)
    run_case("MAX", "missing_document", maximum, False)
