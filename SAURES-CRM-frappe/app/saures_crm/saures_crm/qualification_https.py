"""Canonical HTTP/1.1 bytes for offline qualification. No sockets or real credentials."""
from http.client import HTTPConnection
import json
import re
from urllib.parse import quote, urlencode

from . import bots, speech, westcall
from .qualification_limits import OutsideScope, require


class _MemoryHTTP(HTTPConnection):
    default_port = 443

    def send(self, data):
        self.buffer.extend(data)


def _bot(request, channel, action, token):
    rule = request.rule
    path = request.route
    telegram = channel == "Telegram"
    if action == "download":
        # A local fixture maps the approved event and file to one exact URL.
        prefix = f"{path}/bot{token}" if telegram else path
        return f"{prefix}/{quote(rule.event, safe='')}/{rule.filename}", {}, None
    if telegram:
        path = f"/bot{token}{path}"
    if action == "upload":
        # Match the adapter's multipart fields with a deterministic, unambiguous boundary.
        boundary = "saures-" + rule.digest[:32]
        require(boundary.encode() not in request.payload, "ambiguous multipart data")
        if telegram:
            fields = {"chat_id": rule.peer, "document": (rule.filename, request.payload, "text/plain")}
        else:
            path += "?" + urlencode({"sig": rule.event})
            fields = {"data": (rule.filename, request.payload, "application/octet-stream")}
        body, content_type = bots.encode_multipart_formdata(fields, boundary=boundary)
        return path, {"Content-Type": content_type}, body

    headers = {"Content-Type": "application/json"}
    if not telegram:
        headers["Authorization"] = token
    if action == "receive":
        if telegram:
            data = dict(limit=1, timeout=0, allowed_updates=["message", "edited_message"])
        else:
            query = urlencode(dict(limit=1, timeout=0, types="message_created,message_edited"))
            return path + "?" + query, headers, None
    else:
        require(action == "send", "unknown bot action")
        try:
            text = request.payload.decode("utf-8")
        except UnicodeDecodeError:
            raise OutsideScope("invalid message encoding") from None
        require(text.strip() and "\x00" not in text, "invalid message text")
        data = {"text": text}
        if telegram:
            data = {"chat_id": int(rule.peer), **data}
        else:
            path += "?" + urlencode({"chat_id": rule.peer})
    return path, headers, json.dumps(data).encode()


def _parts(request):
    rule = request.rule
    channel, _, action = rule.action.partition(".")
    if action in ("download", "recording"):
        require(rule.event != "." and ".." not in rule.event, "unsafe file reference")
    # These are deterministic simulator labels, never secrets read from site settings.
    token = rule.account + ":SAURES_OFFLINE_FIXTURE"
    path = request.route
    if channel in bots.HOSTS:
        return _bot(request, channel, action, token)
    if rule.action == "WestCall.recording":
        return path + "/" + quote(rule.event, safe=""), {}, None
    if rule.action == "WestCall.history":
        start, end = rule.history
        require(not (start.microsecond or end.microsecond), "history requires whole seconds")
        body = urlencode(dict(cmd="history", token=token, start=start.strftime(westcall.STAMP),
                              end=end.strftime(westcall.STAMP), type="all", limit=1)).encode()
        return path, {"Content-Type": "application/x-www-form-urlencoded"}, body

    headers = {"Authorization": "Api-Key " + token, "Content-Type": "application/json",
               "x-data-logging-enabled": "false"}
    if rule.action == "SpeechKit.submit":
        return path, headers, speech._payload(request.payload)
    operation = request.provider_id
    require(re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", operation), "invalid recognition ID")
    if rule.action == "SpeechKit.poll":
        return path + "/" + operation, headers, None
    require(rule.action == "SpeechKit.result", "unknown HTTPS action")
    return path + "?" + urlencode({"operationId": operation}), headers, None


def expected(request):
    """Serialize a single journal-validated request, including the HTTP headers and body."""
    path, headers, body = _parts(request)
    client = _MemoryHTTP(request.rule.host, request.rule.port)
    client.auto_open = False
    client.buffer = bytearray()
    client.request(request.method, path, body, headers)
    return bytes(client.buffer)
