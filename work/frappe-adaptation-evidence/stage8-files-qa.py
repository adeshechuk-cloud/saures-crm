"""Synthetic 18808 only. Emit a self-contained script using the shared stage8 QA fixtures.

python3 work/frappe-adaptation-evidence/stage8-files-qa.py | docker exec -i <QA backend> env/bin/python -
"""
from pathlib import Path

if __name__ == "__main__":
    fixture = Path(__file__).with_name("stage8-qa.py").read_text()
    print(fixture.split('if __name__ == "__main__":', 1)[0])
    print(Path(__file__).read_text().split("# Integration checks\n", 1)[1])
    raise SystemExit(0)

# Integration checks
from base64 import b64decode, b64encode
from hashlib import sha256
from io import BytesIO
from PIL import Image
import json
from urllib.parse import urlsplit

LIMIT = 5 * 1024 * 1024
FILENAME = "file.txt"
MIME = "text/plain"
FILE_ID = "synthetic-" + token_hex(16)
UPLOAD_KEY = "upload-" + token_hex(16)
SOURCE_KEY = "source-" + token_hex(16)
BASE = "https://media.example.test"
DOWNLOAD_URL = BASE + "/files/" + SOURCE_KEY
UPLOAD_URL = "https://fu.oneme.ru/api/upload.do?sig=" + UPLOAD_KEY
IMAGE_URL = BASE + "/images/" + SOURCE_KEY
image = BytesIO()
Image.new("RGB", (2, 2), "blue").save(image, format="PNG")
PNG = image.getvalue()
RAW = "Пример вложения\n".encode()
CONTENT = b64encode(RAW).decode()
MEDIA_CALLS = []
DOWNLOADS = {}
ALLOWED = (0, 2)
SECRETS = [*TOKENS, FILE_ID, SOURCE_KEY, UPLOAD_KEY, DOWNLOAD_URL, UPLOAD_URL]


def clean(data):
    assert all(value not in str(data) for value in SECRETS)


def document(index, number):
    update = event(index, number)
    message = update["message"]
    if index == 0:
        message.pop("text")
        message["caption"] = TEXT
        message["document"] = dict(file_id=FILE_ID, file_unique_id="unique-" + str(number),
                                   file_name=FILENAME, mime_type=MIME, file_size=len(RAW))
    else:
        url = DOWNLOAD_URL
        if number == 2:
            url = "https://example.invalid/forbidden"
        if number == 4:
            message["body"]["attachments"] = [
                dict(type="file", filename="preview.png", size=len(PNG), payload=dict(url=IMAGE_URL))
            ]
            return update
        message["body"]["attachments"] = [
            dict(type="file", filename=FILENAME, size=len(RAW), payload=dict(url=url, token=SOURCE_KEY))
        ]
    return update


def file_exchange(channel, token, method, params):
    if method in ("getMe", "/me"):
        return exchange(channel, token, method, params)
    index = TOKENS.index(token)
    assert index in ALLOWED and CHANNELS[index] == channel
    CALLS.append((index, method, params))
    if method == "getUpdates":
        return dict(ok=True, result=[document(index, 1)])
    if method == "/updates":
        return dict(marker=1, updates=[document(index, n) for n in (1, 2, 4)])
    if method == "getFile":
        assert index == 0 and params["file_id"] == FILE_ID
        return dict(ok=True, result=dict(file_id=FILE_ID, file_unique_id="unique-1",
                                         file_path="documents/file.txt", file_size=len(RAW)))
    if method == "/uploads":
        assert index == 2 and params["type"] == "file"
        return dict(url=UPLOAD_URL)
    assert params["chat_id"] == 12345
    if method == "sendDocument":
        assert index == 0 and params["document"] == (FILENAME, RAW, MIME)
        assert params["caption"] == TEXT and params["reply_parameters"]["message_id"] == 1
        result = document(index, 1)["message"]
        result.update(message_id=90, date=int(time()))
        return dict(ok=True, result=result)
    assert method == "/messages" and index == 2
    assert params["attachments"][0]["payload"]["token"] == UPLOAD_KEY
    assert params["text"] == TEXT and params["link"]["mid"] == "mid.1"
    result = document(index, 1)["message"]
    result["body"].update(mid="mid.90", seq=90)
    return dict(message=result)


def media(channel, url, token, upload=None):
    index = TOKENS.index(token)
    assert CHANNELS[index] == channel
    MEDIA_CALLS.append((index, bool(upload)))
    assert urlsplit(url).scheme == "https"
    if upload:
        assert index == 2 and url == UPLOAD_URL and upload == (FILENAME, RAW)
        return json.dumps({"token": UPLOAD_KEY}).encode()
    if index == 0:
        assert urlsplit(url).netloc == "api.telegram.org" and url.endswith("/documents/file.txt")
    else:
        assert index == 2 and url in (DOWNLOAD_URL, IMAGE_URL)
        if url == IMAGE_URL:
            return PNG
    return RAW


def receive():
    for index in ALLOWED:
        result = msg.sync(NAMES[index])
        assert not result["error"]
        dialog = next(row for row in msg.dialogs() if row["account"] == NAMES[index]
                      and str(row["peer"]) == "12345")
        DIALOGS.append(dialog["name"])
        rows = msg.thread(dialog["name"])
        clean(rows)
        assert all(not ({"source", "blob"} & row.keys()) for row in rows)
        row = next(item for item in rows if str(item["external_id"]) in ("1", "mid.1"))
        assert row["attachment"] and row["filename"] == FILENAME
        assert row["mime"] == MIME and row["size"] == len(RAW) and row["available"]
        doc = frappe.get_doc(msg.MESSAGE, row["name"])
        assert doc.source and not doc.blob
        clean(doc.source)
        FIRST.append(row["name"])
        if index == 2:
            invalid = next(item for item in rows if item["external_id"] == "mid.2")
            assert not invalid["available"]
            DOWNLOADS["bad"] = invalid["name"]
            preview = next(item for item in rows if item["external_id"] == "mid.4")
            assert preview["available"] and preview["mime"] == "image/png"
            DOWNLOADS["image"] = preview["name"]
    assert not MEDIA_CALLS and not any(method == "getFile" for _, method, _ in CALLS)
    assert not frappe.db.count("File", {"attached_to_doctype": msg.MESSAGE,
                                       "attached_to_name": ["in", FIRST]})


def protection():
    for channel, url in (("MAX", "https://example.invalid/forbidden"),
                         ("MAX", "http://platform-api2.max.ru/file"),
                         ("MAX", "https://platform-api2.max.ru:443/file"),
                         ("Telegram", "https://api.telegram.org/file/bot0:local/../file.txt")):
        denied(lambda: bots._target(channel, url), bots.Failure)
    before = len(CALLS)
    for user in ("Guest", OTHER):
        frappe.set_user(user)
        for name in FIRST:
            denied(lambda: msg.download(name))
    frappe.set_user(USER)
    assert len(CALLS) == before and not MEDIA_CALLS
    denied(lambda: msg.download(DOWNLOADS["bad"]), frappe.ValidationError)
    assert not MEDIA_CALLS
    for filename, content in (("../file.txt", CONTENT), ("file.html", CONTENT), (FILENAME, "!!!"),
                              (FILENAME, b64encode(b"x" * (LIMIT + 1)).decode())):
        denied(lambda: msg.send(DIALOGS[0], TEXT, str(uuid4()), filename=filename, content=content),
               frappe.ValidationError)
    assert len(CALLS) == before and not MEDIA_CALLS
    max_bytes = b"x" * LIMIT
    assert msg.messenger_files.outgoing(FILENAME, b64encode(max_bytes).decode())[1] == max_bytes
    denied(lambda: msg.messenger_files.outgoing("file.png", CONTENT), frappe.ValidationError)


def private_copy(name):
    doc = frappe.get_doc(msg.MESSAGE, name)
    assert doc.blob and not doc.source and doc.sha == sha256(RAW).hexdigest()
    item = frappe.get_doc("File", doc.blob)
    assert item.is_private and item.file_url.startswith("/private/files/")
    assert item.attached_to_doctype == msg.MESSAGE and item.attached_to_name == name
    data = Path(item.get_full_path()).read_bytes()
    assert data and RAW not in data
    assert not frappe.get_list("File", filters={"name": item.name}, pluck="name")
    assert not frappe.has_permission("File", "read", item)
    doc.sha = "0" * 64
    denied(lambda: msg.messenger_files.read(doc), frappe.ValidationError)


def downloads():
    for pos, index in enumerate(ALLOWED):
        name = FIRST[pos]
        result = msg.download(name)
        assert result["filename"] == FILENAME and result["mime"] == MIME
        assert result["size"] == len(RAW) and b64decode(result["content"], validate=True) == RAW
        assert result["sha"] == sha256(RAW).hexdigest()
        clean(result)
        frappe.db.commit()
        private_copy(name)
        before = len(CALLS)
        assert msg.download(name) == result and len(CALLS) == before
        assert MEDIA_CALLS.count((index, False)) == 1
    image_result = msg.download(DOWNLOADS["image"])
    assert image_result["sha"] == sha256(PNG).hexdigest()
    assert b64decode(image_result["content"], validate=True) == PNG
    frappe.db.commit()
    frappe.set_user(OTHER)
    denied(lambda: msg.download(FIRST[0]))
    frappe.set_user(USER)


def sending_files():
    for pos, index in enumerate(ALLOWED):
        args = dict(name=DIALOGS[pos], body=TEXT, operation=str(uuid4()), reply=FIRST[pos],
                    filename=FILENAME, content=CONTENT)
        before = len(CALLS)
        result = msg.send(**args)
        assert result["status"] == "Принято провайдером"
        frappe.db.commit()
        methods = [method for _, method, _ in CALLS[before:]]
        assert methods == (["sendDocument"] if index == 0 else ["/uploads", "/messages"])
        assert MEDIA_CALLS.count((index, True)) == int(index == 2)
        assert msg.send(**args) == result and len(CALLS) == before + len(methods)
        denied(lambda: msg.send(**{**args, "content": b64encode(b"changed").decode()}), api.SauresConflict)
        rows = msg.thread(DIALOGS[pos])
        clean(rows)
        sent = [r for r in rows if r["direction"] == "out"]
        assert len(sent) == 1 and sent[0]["name"] == result["name"] and sent[0]["attachment"]
        private_copy(result["name"])
        reads = len(MEDIA_CALLS)
        assert msg.download(result["name"])["sha"] == sha256(RAW).hexdigest()
        assert len(MEDIA_CALLS) == reads


frappe.init("saures-test.localhost", sites_path="sites")
frappe.connect()
assert frappe.conf.get("saures_catalog_test_mode") == 1
assert frappe.conf.get("saures_local_owner") == os.environ["SAURES_OWNER"]
assert frappe.conf.get("mute_emails") and frappe.conf.get("disable_scheduler")
assert frappe.conf.get("saures_messenger_network") != 1
frappe.set_user("Administrator")
try:
    print("Synthetic files", TAG, flush=True)
    assert bots.MAX_FILE == LIMIT
    denied(lambda: bots.media("MAX", DOWNLOAD_URL, TOKENS[2]), bots.Failure)
    with patch.dict(frappe.conf, saures_max_media_hosts=["media.example.test"]), \
            patch.object(bots, "exchange", file_exchange), patch.object(bots, "media", media):
        for check in (settings, receive, protection, downloads, sending_files):
            print("CHECK", check.__name__, flush=True)
            check()
            frappe.db.commit()
            print("OK", check.__name__, flush=True)
        print("Browser", *DIALOGS, flush=True)
except Exception as exc:
    frappe.db.rollback()
    print("FAIL", type(exc).__name__, flush=True)
    for frame in traceback.extract_tb(exc.__traceback__):
        print(Path(frame.filename).name, frame.lineno, frame.name, flush=True)
    raise SystemExit(1) from None
finally:
    frappe.destroy()
