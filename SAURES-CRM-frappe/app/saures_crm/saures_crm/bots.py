"""Bot API only. The synthetic site rejects every real HTTPS request."""
import asyncio
from contextlib import closing
from datetime import datetime, timezone, timedelta
from http.client import HTTPSConnection
import json
import re
from urllib.parse import urlencode

import frappe
import maxapi
from maxapi.client.default import DefaultConnectionProperties
from maxapi.types.message import NewMessageLink
import telegram
from telegram.request import BaseRequest

from . import mail_transport

HOSTS = {"Telegram": "api.telegram.org", "MAX": "platform-api2.max.ru"}
LIMIT = 2 * 1024 * 1024


class Failure(Exception):
    def __init__(self, message, *, retry=0, revoked=False, rejected=False):
        super().__init__(message)
        self.retry = retry
        self.revoked = revoked
        self.rejected = rejected


def validate_token(channel, token):
    pattern = r"[0-9]{1,20}:[a-zA-Z0-9_-]{20,230}" if channel == "Telegram" else r"[a-zA-Z0-9_.:-]{16,256}"
    if not isinstance(token, str) or not re.fullmatch(pattern, token):
        raise frappe.ValidationError("Проверьте формат токена бота")


def exchange(channel, token, method, params):
    if (frappe.local.site == "saures-test.localhost" or frappe.conf.get("saures_catalog_test_mode")
            or frappe.conf.get("saures_messenger_network") != 1):
        raise Failure("Внешняя сеть отключена", rejected=True)
    validate_token(channel, token)
    host = HOSTS[channel]
    headers = {"Content-Type": "application/json"}
    verb, body = "POST", json.dumps(params).encode()
    if channel == "Telegram":
        path = "/bot" + token + "/" + method
    else:
        headers["Authorization"] = token
        path = method
        if method in ("/me", "/updates"):
            verb, body = "GET", None
            if params:
                path += "?" + urlencode(params)
        else:
            path += "?" + urlencode({"chat_id": params["chat_id"]})
            body = json.dumps({k: v for k, v in params.items() if k != "chat_id"}).encode()
    try:
        with closing(HTTPSConnection(host, timeout=mail_transport.TIMEOUT)) as client:
            client.sock = mail_transport._connect(host, 443, mail_transport.TIMEOUT)
            client.request(verb, path, body, headers)
            response = client.getresponse()
            if response.status in (401, 403):
                raise Failure("Ошибка авторизации", revoked=True, rejected=True)
            if response.status == 429:
                delay = response.getheader("Retry-After", "60")
                raise Failure("Ограничение частоты", retry=int(delay) if delay.isdigit() else 60, rejected=True)
            if response.status != 200 or response.length and response.length > LIMIT:
                raise Failure("Ошибка ответа провайдера")
            raw = response.read(LIMIT + 1)
            if len(raw) > LIMIT or response.length:
                raise Failure("Неполный или слишком большой ответ")
            return json.loads(raw)
    except Failure:
        raise
    except Exception:
        raise Failure("Ошибка соединения") from None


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
        if method != "POST" or endpoint not in ("getMe", "getUpdates", "sendMessage"):
            raise Failure("Запрещён метод Telegram")
        try:
            data = exchange("Telegram", self.token, endpoint, request_data.parameters if request_data else {})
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
        if (method, path) not in (("GET", "/me"), ("GET", "/updates"), ("POST", "/messages")):
            raise Failure("Запрещён метод MAX")
        data = exchange("MAX", self.headers["Authorization"], path, {**params, **kwargs.get("json", {})})
        if data.get("success") is False or data.get("code"):
            raise Failure("Запрос отклонён", rejected=True)
        return MaxResponse(data)


async def _call(channel, token, method, params):
    if channel == "Telegram":
        request = TelegramRequest(token)
        # Bot logs its URL in debug mode. Only the isolated transport receives the actual token.
        bot = telegram.Bot("0:local", request=request, get_updates_request=request)
        try:
            if method == "getMe":
                return (await bot.get_me()).to_dict()
            if method == "getUpdates":
                return [item.to_dict() for item in await bot.get_updates(**params)]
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


def batch(channel, token, cursor):
    if channel == "Telegram":
        params = dict(limit=50, timeout=0, allowed_updates=["message", "edited_message"])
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


def event(channel, update):
    if channel == "Telegram":
        msg = update.get("edited_message") or update.get("message")
        if not msg or msg["chat"]["type"] != "private":
            return
        peer = msg["chat"]["id"]
        sender = msg["from"]["id"]
        if sender != peer:
            return
        title = msg["chat"].get("first_name") or str(peer)
        mid, stamp = str(msg["message_id"]), msg["date"]
        edited = msg.get("edit_date")
        body = msg.get("text") or msg.get("caption") or ""
        reply = msg.get("reply_to_message", {}).get("message_id")
        attachment = next((k for k in ("document", "photo", "audio", "video", "voice") if msg.get(k)), "")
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
        attachment = ", ".join(a["type"] for a in data.get("attachments") or [])[:100]
    if (type(peer) is not int or type(sender) is not int or not isinstance(mid, str)
            or not mid or len(mid) > 140 or not isinstance(body, str) or len(body) > 4096):
        raise Failure("Неверное сообщение")
    return dict(peer=str(peer), sender=str(sender), title=title[:120], external_id=mid,
                stamp=datetime.fromtimestamp(stamp, timezone.utc).replace(tzinfo=None),
                edited=datetime.fromtimestamp(edited, timezone.utc).replace(tzinfo=None) if edited else None,
                body=body, reply=str(reply or ""), attachment=attachment)


def transmit(channel, token, peer, body, reply):
    params = dict(chat_id=int(peer), text=body)
    if channel == "Telegram":
        if reply:
            params["reply_parameters"] = telegram.ReplyParameters(message_id=int(reply))
        data = request(channel, token, "sendMessage", params)
        if data["chat"]["id"] != int(peer) or type(data["message_id"]) is not int:
            raise Failure("Не подтверждён адресат")
        return str(data["message_id"])
    if reply:
        params["link"] = NewMessageLink(type="reply", mid=reply)
    data = request(channel, token, "/messages", params)["message"]
    if data["recipient"]["chat_id"] != int(peer):
        raise Failure("Не подтверждён адресат")
    mid = data["body"]["mid"]
    if not isinstance(mid, str) or not mid or len(mid) > 140:
        raise Failure("Не подтверждён идентификатор")
    return mid
