"""Bot API only. The synthetic site rejects every real HTTPS request."""
import asyncio
from contextlib import closing
from datetime import datetime, timezone, timedelta
from http.client import HTTPSConnection
import json
import logging
import re
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib3.filepost import encode_multipart_formdata

import frappe
import maxapi
from maxapi.client.default import DefaultConnectionProperties
from maxapi.types.message import NewMessageLink
from maxapi.types.attachments.upload import AttachmentUpload, AttachmentPayload
from maxapi.enums.upload_type import UploadType
import telegram
from telegram.request import BaseRequest

from . import mail_transport

HOSTS = {"Telegram": "api.telegram.org", "MAX": "platform-api2.max.ru"}
LIMIT = 2 * 1024 * 1024
MAX_FILE = 5 * 1024 * 1024
MAX_FILE_UPLOAD = ("fu.oneme.ru", "/api/upload.do")


class Failure(Exception):
    def __init__(self, message, *, retry=0, revoked=False, rejected=False):
        super().__init__(message)
        self.retry = retry
        self.revoked = revoked
        self.rejected = rejected


class AttachmentNotReady(Failure):
    """MAX explicitly rejected a message because its uploaded file is still processing."""


def validate_token(channel, token):
    pattern = r"[0-9]{1,20}:[a-zA-Z0-9_-]{20,230}" if channel == "Telegram" else r"[a-zA-Z0-9_.:-]{16,256}"
    if not isinstance(token, str) or not re.fullmatch(pattern, token):
        raise frappe.ValidationError("Проверьте формат токена бота")


def _network():
    if (mail_transport.offline_site(frappe.local.site, frappe.conf)
            or frappe.conf.get("saures_messenger_network") != 1):
        raise Failure("Внешняя сеть отключена", rejected=True)


def _https(host, path, verb, headers, body, limit):
    try:
        with closing(HTTPSConnection(host, timeout=mail_transport.TIMEOUT)) as client:
            client.sock = mail_transport._connect(host, 443, mail_transport.TIMEOUT)
            client.request(verb, path, body, headers)
            response = client.getresponse()
            if response.status in (401, 403):
                if host == HOSTS["Telegram"] or "Authorization" in headers:
                    raise Failure("Ошибка авторизации", revoked=True, rejected=True)
                raise Failure("Вложение недоступно", rejected=True)
            if response.status == 429:
                delay = response.getheader("Retry-After", "60")
                raise Failure("Ограничение частоты", retry=int(delay) if delay.isdigit() else 60, rejected=True)
            processing = (response.status == 400 and host == HOSTS["MAX"] and verb == "POST"
                          and path.startswith("/messages?"))
            if (response.status != 200 and not processing) or (response.length and response.length > limit):
                raise Failure("Ошибка ответа провайдера")
            raw = response.read(limit + 1)
            if not raw or len(raw) > limit or response.length:
                raise Failure("Неполный или слишком большой ответ")
            if processing:
                if json.loads(raw).get("code") == "attachment.not.ready":
                    raise AttachmentNotReady("Вложение ещё обрабатывается", rejected=True)
                raise Failure("Ошибка ответа провайдера")
            return raw
    except Failure:
        raise
    except Exception:
        raise Failure("Ошибка соединения") from None


def _target(channel, url, *, upload=False):
    if not isinstance(url, str) or len(url) > 4096 or not re.fullmatch(r"[!-~]+", url):
        raise Failure("Недопустимый адрес вложения")
    try:
        target = urlsplit(url)
    except ValueError:
        raise Failure("Недопустимый адрес вложения") from None
    if (target.scheme != "https" or not target.hostname or target.fragment or not target.path.startswith("/")
            or target.netloc != target.hostname or "\\" in url):
        raise Failure("Недопустимый адрес вложения")
    host = target.hostname
    path = target.path + ("?" + target.query if target.query else "")
    if channel == "Telegram":
        prefix = "/file/bot0:local/"
        if (host != HOSTS[channel] or not path.startswith(prefix)
                or not re.fullmatch(r"[a-zA-Z0-9_./-]+", path[len(prefix):])
                or ".." in path or "//" in path):
            raise Failure("Недопустимый путь Telegram")
        path = path[len(prefix):]
    elif upload:
        signatures = parse_qs(target.query, keep_blank_values=True).get("sig", [])
        if (host, target.path) != MAX_FILE_UPLOAD or len(signatures) != 1 or not signatures[0]:
            raise Failure("Недопустимый адрес загрузки MAX")
    else:
        # A CDN must be explicitly approved on the server. Never forward bot credentials to it.
        approved = frappe.conf.get("saures_max_media_hosts") or []
        if host == HOSTS[channel] or not isinstance(approved, list) or host not in approved:
            raise Failure("Домен вложений MAX не разрешён")
    return host, path


def media(channel, url, token, upload=None):
    _network()
    validate_token(channel, token)
    host, path = _target(channel, url, upload=upload is not None)
    if channel == "Telegram":
        if upload:
            raise Failure("Неверный тип загрузки")
        path = "/file/bot" + token + "/" + path
    if upload:
        filename, raw = upload
        body, content_type = encode_multipart_formdata({"data": (filename, raw, "application/octet-stream")})
        return _https(host, path, "POST", {"Content-Type": content_type}, body, LIMIT)
    return _https(host, path, "GET", {}, None, MAX_FILE)


def exchange(channel, token, method, params):
    _network()
    validate_token(channel, token)
    host = HOSTS[channel]
    headers = {"Content-Type": "application/json"}
    verb, body = "POST", None
    if channel == "Telegram":
        path = "/bot" + token + "/" + method
        if method == "sendDocument":
            fields = {k: json.dumps(v) if isinstance(v, dict) else str(v) for k, v in params.items()
                      if k != "document"}
            fields["document"] = params["document"]
            body, headers["Content-Type"] = encode_multipart_formdata(fields)
        else:
            body = json.dumps(params).encode()
    else:
        headers["Authorization"] = token
        path = method
        if method in ("/me", "/updates", "/uploads"):
            verb = "POST" if method == "/uploads" else "GET"
            if params:
                path += "?" + urlencode(params)
        else:
            path += "?" + urlencode({"chat_id": params["chat_id"]})
            body = json.dumps({k: v for k, v in params.items() if k != "chat_id"}).encode()
    try:
        return json.loads(_https(host, path, verb, headers, body, LIMIT))
    except ValueError:
        raise Failure("Неверный ответ провайдера") from None


class TelegramRequest(BaseRequest):
    read_timeout = mail_transport.TIMEOUT

    def __init__(self, token):
        self.token = token
        self.failure = None

    async def initialize(self):
        pass

    async def shutdown(self):
        pass

    async def do_request(self, url, method, request_data=None, **kwargs):
        endpoint = url.rsplit("/", 1)[-1]
        if method != "POST" or endpoint not in ("getMe", "getUpdates", "getBusinessConnection",
                                                "sendMessage", "getFile", "sendDocument"):
            raise Failure("Запрещён метод Telegram")
        try:
            params = request_data.parameters if request_data else {}
            if endpoint == "sendDocument":
                params.update(request_data.multipart_data)
            data = exchange("Telegram", self.token, endpoint, params)
        except Failure as exc:
            self.failure = exc
            raise
        return (200 if data.get("ok") is True else data.get("error_code", 400)), json.dumps(data).encode()


class MaxResponse:
    status = 200
    ok = True

    def __init__(self, data):
        self.data = data

    async def text(self):
        return json.dumps(self.data)


class MaxBot(maxapi.Bot):
    async def ensure_session(self):
        # No aiohttp connection, redirect, background polling or automatic retry.
        return self

    async def request(self, method, url, params, **kwargs):
        path = url.removeprefix("https://" + HOSTS["MAX"])
        if (method, path) not in (("GET", "/me"), ("GET", "/updates"), ("POST", "/messages"), ("POST", "/uploads")):
            raise Failure("Запрещён метод MAX")
        data = exchange("MAX", self.headers["Authorization"], path, {**params, **kwargs.get("json", {})})
        if data.get("success") is False or data.get("code"):
            raise Failure("Запрос отклонён", rejected=True)
        return MaxResponse(data)


async def _call(channel, token, method, params):
    if channel == "Telegram":
        if logging.getLogger("telegram.Bot").isEnabledFor(logging.DEBUG):
            raise Failure("Отключите отладочное журналирование Telegram", rejected=True)
        request = TelegramRequest(token)
        # Bot logs its URL in debug mode. Only the isolated transport receives the actual token.
        bot = telegram.Bot("0:local", request=request, get_updates_request=request)
        try:
            if method == "getMe":
                return (await bot.get_me()).to_dict()
            if method == "getUpdates":
                return [item.to_dict() for item in await bot.get_updates(**params)]
            if method == "getBusinessConnection":
                return (await bot.get_business_connection(**params)).to_dict()
            if method == "getFile":
                item = await bot.get_file(params["file_id"])
                if (item.file_id != params["file_id"] or not item.file_path
                        or not item.file_path.startswith("https://api.telegram.org/file/bot0:local/")):
                    raise Failure("Недопустимый путь Telegram")
                if item.file_size and item.file_size > MAX_FILE:
                    raise Failure("Слишком большой файл")
                return media(channel, item.file_path, token)
            if method == "sendDocument":
                return (await bot.send_document(**params)).to_dict()
            if method == "sendMessage":
                return (await bot.send_message(**params)).to_dict()
        except telegram.error.TelegramError:
            if request.failure:
                raise request.failure
            raise
    else:
        if not token:
            raise Failure("Токен отсутствует", rejected=True)
        bot = MaxBot(token, auto_requests=False, default_connection=DefaultConnectionProperties(max_retries=0),
                     after_upload_attempts=1)
        if method == "/me":
            return (await bot.get_me()).model_dump()
        if method == "/updates":
            return await bot.get_updates(**params)
        if method == "/messages":
            attachment = params.pop("file", None)
            if attachment:
                address = await bot.get_upload_url(UploadType.FILE)
                uploaded = json.loads(media(channel, address.url, token, upload=attachment))
                if not isinstance(uploaded.get("token"), str) or not uploaded["token"]:
                    raise Failure("Нет подтверждения загрузки", rejected=True)
                params["attachments"] = [AttachmentUpload(type=UploadType.FILE,
                                           payload=AttachmentPayload(token=uploaded["token"]))]
            try:
                result = await bot.send_message(**params)
            except AttachmentNotReady:
                if not attachment:
                    raise
                await asyncio.sleep(1)
                result = await bot.send_message(**params)
            return result.model_dump()
    raise Failure("Неизвестный метод")


def request(channel, token, method, params):
    try:
        return asyncio.run(_call(channel, token, method, params))
    except Failure:
        raise
    except telegram.error.RetryAfter as exc:
        seconds = exc.retry_after
        if isinstance(seconds, timedelta):
            seconds = seconds.total_seconds()
        raise Failure("Ограничение частоты", retry=int(seconds), rejected=True) from None
    except (telegram.error.InvalidToken, telegram.error.Forbidden):
        raise Failure("Ошибка авторизации", revoked=True, rejected=True) from None
    except Exception:
        raise Failure("Неверный ответ провайдера") from None


def identity(channel, token):
    data = request(channel, token, "getMe" if channel == "Telegram" else "/me", {})
    key = "id" if channel == "Telegram" else "user_id"
    if not isinstance(data, dict) or data.get("is_bot") is not True or type(data.get(key)) is not int:
        raise Failure("Не подтверждён тип аккаунта")
    return str(data[key])


def business_connection(token, connection_id, owner=None):
    data = request("Telegram", token, "getBusinessConnection", {"business_connection_id": connection_id})
    user = (data.get("user") or {}).get("id")
    if (data.get("id") != connection_id or data.get("is_enabled") is not True
            or type(user) is not int or user <= 0 or (owner and str(user) != owner)):
        raise Failure("Подключение Telegram Business недоступно", revoked=True, rejected=True)
    return str(user), (data.get("rights") or {}).get("can_reply") is True


def batch(channel, token, cursor, business_id=None):
    if channel == "Telegram":
        params = dict(limit=50, timeout=0, allowed_updates=["message", "edited_message"])
        if business_id:
            params["allowed_updates"] = ["business_connection", "business_message",
                                         "edited_business_message", "deleted_business_messages"]
        if cursor:
            params["offset"] = int(cursor)
        events = request(channel, token, "getUpdates", params)
        if not isinstance(events, list) or len(events) > 50:
            raise Failure("Некорректный пакет")
        ids = [event["update_id"] for event in events]
        if any(type(i) is not int or i < 0 for i in ids):
            raise Failure("Некорректная контрольная точка")
        return events, str(max(ids) + 1) if ids else cursor
    params = dict(limit=50, timeout=0, types=["message_created", "message_edited"])
    if cursor:
        params["marker"] = int(cursor)
    data = request(channel, token, "/updates", params)
    if type(data.get("marker")) is not int or not isinstance(data.get("updates"), list) or len(data["updates"]) > 50:
        raise Failure("Некорректный пакет")
    return data["updates"], str(data["marker"])


def event(channel, update, business_id=None, business_user=None):
    source = filename = mime = ""
    size = 0
    if channel == "Telegram":
        if business_id:
            msg = update.get("edited_business_message") or update.get("business_message")
            if not msg or msg.get("business_connection_id") != business_id or msg.get("sender_business_bot"):
                return
        else:
            msg = update.get("edited_message") or update.get("message")
            if msg and (msg.get("business_connection_id") or msg.get("sender_business_bot")):
                return
        if not msg or msg["chat"]["type"] != "private":
            return
        peer = msg["chat"]["id"]
        sender = msg["from"]["id"]
        if sender != peer and (not business_user or str(sender) != business_user):
            return
        title = msg["chat"].get("first_name") or str(peer)
        mid, stamp = str(msg["message_id"]), msg["date"]
        edited = msg.get("edit_date")
        body = msg.get("text") or msg.get("caption") or ""
        reply = msg.get("reply_to_message", {}).get("message_id")
        attachment = next((k for k in ("document", "photo", "audio", "video", "voice") if msg.get(k)), "")
        if attachment:
            item = msg[attachment][-1] if attachment == "photo" else msg[attachment]
            source = item.get("file_id") or ""
            filename = item.get("file_name") or ""
            mime = item.get("mime_type") or ""
            size = item.get("file_size") or 0
    else:
        if update["update_type"] not in ("message_created", "message_edited"):
            return
        msg = update["message"]
        if msg["recipient"].get("chat_type") != "dialog":
            return
        peer, sender = msg["recipient"]["chat_id"], msg["sender"]["user_id"]
        title = msg["sender"].get("first_name") or str(sender)
        data = msg["body"]
        mid, stamp = data["mid"], msg["timestamp"] / 1000
        edited = update["timestamp"] / 1000 if update["update_type"] == "message_edited" else None
        body = data.get("text") or ""
        reply = (msg.get("link") or {}).get("message", {}).get("mid")
        items = data.get("attachments") or []
        attachment = ", ".join(a["type"] for a in items)[:100]
        if len(items) == 1 and attachment in ("file", "image", "audio", "video"):
            item = items[0]
            source = (item.get("payload") or {}).get("url") or ""
            if attachment == "video" and not source:
                urls = item.get("urls") or {}
                source = next((urls[k] for k in ("mp4_360", "mp4_480", "mp4_720", "mp4_1080")
                               if urls.get(k)), "")
            filename = item.get("filename") or ""
            mime = item.get("mime_type") or ""
            size = item.get("size") or 0
    if (type(peer) is not int or type(sender) is not int or not isinstance(mid, str)
            or not mid or len(mid) > 140 or not isinstance(body, str) or len(body) > 4096):
        raise Failure("Неверное сообщение")
    return dict(peer=str(peer), sender=str(sender), title=title[:120], external_id=mid,
                stamp=datetime.fromtimestamp(stamp, timezone.utc).replace(tzinfo=None),
                edited=datetime.fromtimestamp(edited, timezone.utc).replace(tzinfo=None) if edited else None,
                body=body, reply=str(reply or ""), attachment=attachment, source=source,
                filename=filename, size=size, mime=mime)


def check_receipt(item, file, size_key, name_key):
    filename, raw, _ = file
    if (not item or item.get(name_key) not in (None, filename)
            or item.get(size_key) not in (None, len(raw))):
        raise Failure("Не подтверждено вложение")


def transmit(channel, token, peer, body, reply, file=None, business_id=None):
    params = dict(chat_id=int(peer), text=body)
    if channel == "Telegram":
        if business_id:
            params["business_connection_id"] = business_id
        if reply:
            params["reply_parameters"] = telegram.ReplyParameters(message_id=int(reply))
        if file:
            filename, raw, mime = file
            params["document"] = telegram.InputFile(raw, filename=filename)
            # Use the validated type instead of platform-dependent filename guessing.
            params["document"].mimetype = mime
            params["caption"] = params.pop("text")
            data = request(channel, token, "sendDocument", params)
        else:
            data = request(channel, token, "sendMessage", params)
        if (data.get("business_connection_id") != business_id
                or data["chat"]["id"] != int(peer) or data["chat"].get("type") != "private"
                or type(data["message_id"]) is not int or data["message_id"] <= 0):
            raise Failure("Не подтверждён адресат")
        if file:
            document = data.get("document") or {}
            if not document.get("file_id"):
                raise Failure("Не подтверждено вложение")
            check_receipt(document, file, "file_size", "file_name")
        return str(data["message_id"])
    if reply:
        params["link"] = NewMessageLink(type="reply", mid=reply)
    if file:
        params["file"] = file[:2]
    data = request(channel, token, "/messages", params)["message"]
    if data["recipient"]["chat_id"] != int(peer) or data["recipient"].get("chat_type") != "dialog":
        raise Failure("Не подтверждён адресат")
    mid = data["body"]["mid"]
    if file:
        items = data["body"].get("attachments") or []
        if len(items) != 1 or items[0].get("type") != "file":
            raise Failure("Не подтверждено вложение")
        check_receipt(items[0], file, "size", "filename")
    if not isinstance(mid, str) or not mid or len(mid) > 140:
        raise Failure("Не подтверждён идентификатор")
    return mid
