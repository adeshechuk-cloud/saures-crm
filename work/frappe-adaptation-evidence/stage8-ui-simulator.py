"""Generate the test-only Gunicorn configuration from the isolated attachment fixtures."""
from pathlib import Path
import subprocess
import sys

if __name__ == "__main__":
    wire = Path(__file__).with_name("stage8-bot-wire.py")
    source = subprocess.check_output([sys.executable, str(wire), "--formats"], text=True)
    args = set(sys.argv[1:])
    if not args <= {"--samples", "--previews"}:
        raise SystemExit("Expected --samples, --previews or no arguments")
    if "--previews" in args:
        fixtures = wire.with_name("stage8-preview-samples.json").read_text()
        source = source.replace("from email import policy",
            "FORMAT_SAMPLES.update({k: b64decode(v, validate=True) for k,v in json.loads("
            + repr(fixtures) + ").items()})\nfrom email import policy", 1)
    if "--samples" in args:
        print(source.split("from email import policy", 1)[0])
        print("print(json.dumps({key: b64encode(raw).decode() for key, raw in FORMAT_SAMPLES.items()}))")
        raise SystemExit(0)
    print(source.split("def response(", 1)[0])
    handler = source.split("class Handler(", 1)[1].split("def run_case(", 1)[0]
    print("class Handler(" + handler.replace("workers.append", "wire_threads.append"))
    print(Path(__file__).read_text().split("# Synthetic service\n", 1)[1])
    raise SystemExit(0)

# Synthetic service
import os
from copy import deepcopy
from time import time

assert os.environ["SAURES_SITE"] == "saures-test.localhost"
assert set(FORMAT_SAMPLES) == set(MIME) and not SKIPPED
assert files.MIME == {"." + ext: mime for ext, mime in MIME.items()}
errors, wire_threads = [], []
uploads = {}


def only_synthetic():
    if (frappe.local.site != "saures-test.localhost"
            or not frappe.conf.get("saures_catalog_test_mode")
            or frappe.conf.get("saures_messenger_network")
            or frappe.conf.get("saures_qualification")
            or frappe.conf.get("saures_max_media_hosts") != ["media.example.test"]):
        raise bots.Failure("Synthetic site required", rejected=True)


def incoming(channel):
    result = []
    for index, (ext, raw) in enumerate(sorted(FORMAT_SAMPLES.items()), 1):
        name = f"in.{ext}"
        if channel == "Telegram":
            item = deepcopy(TG_MSG)
            item.update(message_id=index, date=int(time()))
            item["document"].update(file_id=ext, file_unique_id="unique-" + ext, file_name=name,
                                    file_size=len(raw), mime_type=MIME[ext])
            result.append(dict(update_id=index, message=item))
        else:
            item = deepcopy(MAX_MSG)
            item.update(timestamp=int(time() * 1000))
            item["body"].update(mid=f"mid.{index}", seq=index)
            item["body"]["attachments"][0].update(filename=name, size=len(raw), mime_type=MIME[ext],
                payload=dict(url=f"https://media.example.test/{ext}", token="in-" + ext))
            result.append(dict(update_type="message_created", message=item))
    return result


def uploaded(headers, raw, field, channel):
    part = parts(headers, raw)[field]
    name = part.get_filename()
    ext = Path(name).suffix[1:]
    assert name == f"out.{ext}" and part.get_payload(decode=True) == FORMAT_SAMPLES[ext]
    assert part.get_content_type() == (MIME[ext] if channel == "Telegram" else "application/octet-stream")
    print("VERIFIED", channel, ext, sha256(FORMAT_SAMPLES[ext]).hexdigest(), flush=True)
    return ext


def response(method, host, path, headers, raw):
    assert headers["Host"] == host
    route = urlsplit(path)
    name = route.path.rsplit("/", 1)[-1]
    if host == bots.HOSTS["Telegram"]:
        assert not headers.get("Authorization")
        if method == "GET":
            assert path == f"/file/bot{TG}/documents/{name}"
            return FORMAT_SAMPLES[name]
        assert method == "POST" and path == f"/bot{TG}/{name}"
        if name == "getMe":
            data = TG_BOT
        elif name == "getUpdates":
            data = [] if json.loads(raw).get("offset") else incoming("Telegram")
        elif name == "getFile":
            ext = json.loads(raw)["file_id"]
            data = dict(file_id=ext, file_unique_id="unique-" + ext, file_path="documents/" + ext,
                        file_size=len(FORMAT_SAMPLES[ext]))
        else:
            assert name == "sendDocument"
            assert parts(headers, raw)["chat_id"].get_content() == PEER
            ext = uploaded(headers, raw, "document", "Telegram")
            data = dict(TG_MSG, message_id=100+list(sorted(MIME)).index(ext), date=int(time()), **{"from": TG_BOT})
            data["document"] = dict(file_id="out-" + ext, file_unique_id="out-unique-" + ext,
                                    file_name="out." + ext, file_size=len(FORMAT_SAMPLES[ext]), mime_type=MIME[ext])
        return dict(ok=True, result=data)
    if host == bots.HOSTS["MAX"]:
        assert headers["Authorization"] == MAX
        if name == "me":
            return MAX_BOT
        if name == "updates":
            return dict(marker=10, updates=[] if "marker" in parse_qs(route.query) else incoming("MAX"))
        if name == "uploads":
            assert method == "POST" and parse_qs(route.query) == {"type": ["file"]}
            return dict(url=UPLOAD)
        assert method == "POST" and name == "messages" and parse_qs(route.query) == {"chat_id": [PEER]}
        data = json.loads(raw)
        ext = uploads.pop(data["attachments"][0]["payload"]["token"])
        body = dict(mid=f"mid.out.{ext}", seq=100+list(sorted(MIME)).index(ext), text=data["text"], attachments=[
            dict(type="file", filename="out." + ext, size=len(FORMAT_SAMPLES[ext]),
                 payload=dict(url=CDN, token="out-" + ext))])
        return dict(message=dict(MAX_MSG, sender=MAX_BOT, body=body, timestamp=int(time()*1000)))
    assert not headers.get("Authorization")
    if method == "GET":
        assert host == "media.example.test" and path == "/" + name
        return FORMAT_SAMPLES[name]
    assert method == "POST" and "https://" + host + path == UPLOAD
    ext = uploaded(headers, raw, "data", "MAX")
    token = secrets.token_hex(16)
    uploads[token] = ext
    return dict(token=token)


# Applied only within this isolated Gunicorn process, with no external socket fallback.
bots._network = only_synthetic
bots.mail_transport = SimpleNamespace(TIMEOUT=bots.mail_transport.TIMEOUT, _connect=connect)
