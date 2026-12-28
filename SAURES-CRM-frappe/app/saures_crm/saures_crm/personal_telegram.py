"""Personal Telegram on the isolated simulator. No network client is installed by default."""
import asyncio
from datetime import datetime, timedelta, timezone
import json
import os

import frappe
from frappe.utils import now_datetime
from frappe.utils.password import remove_encrypted_password, set_encrypted_password

from . import bots, messenger as m
from .counterparty.install import allowed_site
from .integration_log import post

CHANNEL = "Telegram · личный (имитатор)"
# Only the QA process supplies this factory. No client class or endpoint from RPC/config.
simulator = None


def available():
    owner = os.environ.get("SAURES_OWNER")
    return bool(simulator and owner and frappe.conf.get("saures_local_owner") == owner
                and os.environ.get("SAURES_SITE") == frappe.local.site == "saures-test.localhost"
                and allowed_site()
                and frappe.conf.get("saures_messenger_network") == 0
                and frappe.conf.get("disable_scheduler") == 1 and frappe.conf.get("mute_emails") == 1)


@post
def profiles():
    m._user()
    return list(simulator.profiles) if available() else []


def _save(doc, state):
    doc.token = "********"
    m._store(doc)
    state.update(account=doc.name, employee=doc.employee)
    set_encrypted_password(m.ACCOUNT, doc.name, json.dumps(state), "token")


def _clear(doc, error=None):
    doc.update(dict(token=None, enabled=0, verified=0, cursor=None, retry_at=None, error=error))
    m._store(doc)
    remove_encrypted_password(m.ACCOUNT, doc.name, "token")
    return m._public(doc)


def _read(doc):
    if not available() or doc.channel != CHANNEL or doc.employee != frappe.session.user or not doc.token:
        raise frappe.PermissionError
    state = json.loads(doc.get_password("token"))
    if (state["account"], state["employee"]) != (doc.name, doc.employee):
        raise frappe.PermissionError
    return state


async def _exchange(state, action, *, proof="", peer="", days=0, body="", reply=""):
    from telethon import errors
    client = simulator(state["profile"], state.get("session"))
    try:
        await client.connect()
        if action == "start":
            sent = await client.send_code_request(client.phone_number)
            return dict(session=client.session.save(), challenge=sent.phone_code_hash)
        if action in ("code", "password"):
            try:
                if action == "code":
                    me = await client.sign_in(phone=client.phone_number, code=proof,
                                              phone_code_hash=state["challenge"])
                else:
                    me = await client.sign_in(password=proof)
            except errors.SessionPasswordNeededError:
                return "password"
            except (errors.PhoneCodeInvalidError, errors.PasswordHashInvalidError):
                return "invalid"
            if not me or me.bot or not me.id:
                raise bots.Failure("Ошибка авторизации", revoked=True)
            return dict(session=client.session.save(), identity=str(me.id))
        if action == "revoke":
            return await client.log_out()
        me = await client.get_me()
        if not me or me.bot or str(me.id) != state["identity"]:
            raise bots.Failure("Ошибка авторизации", revoked=True)
        dialogs = {str(d.id): d for d in await client.get_dialogs(limit=50)
                   if d.is_user and not d.entity.bot and not d.entity.deleted and d.id != me.id}
        if action == "dialogs":
            return [dict(peer=k, title=d.name[:120]) for k, d in dialogs.items()]
        if peer not in dialogs:
            raise frappe.PermissionError
        dialog = dialogs[peer]
        if action == "send":
            result = await client.send_message(dialog.input_entity, body, parse_mode=None,
                                               link_preview=False, reply_to=int(reply) if reply else None)
            if not result.out or result.chat_id != dialog.id or not result.id:
                raise bots.Failure("Не подтверждён адресат")
            return str(result.id)
        end = datetime.now(timezone.utc)
        start = end - timedelta(days=days)
        events = []
        for msg in await client.get_messages(dialog.input_entity, limit=50):
            if msg.chat_id != dialog.id or msg.sender_id != (me.id if msg.out else dialog.id):
                raise frappe.PermissionError
            if not start <= msg.date <= end or not msg.id or not msg.raw_text:
                continue
            events.append(dict(peer=peer, title=dialog.name[:120], sender=str(msg.sender_id),
                               external_id=str(msg.id), stamp=msg.date, edited=msg.edit_date,
                               body=msg.raw_text, attachment="", source=None, filename=None,
                               size=0, mime=None))
        return events
    except errors.FloodWaitError as exc:
        raise bots.Failure("Ограничение частоты", retry=exc.seconds, rejected=True) from None
    except (errors.UnauthorizedError, errors.PhoneCodeExpiredError):
        raise bots.Failure("Ошибка авторизации", revoked=True, rejected=True) from None
    finally:
        await client.disconnect()


def _run(state, action, **kwargs):
    try:
        return asyncio.run(_exchange(state, action, **kwargs))
    except (bots.Failure, frappe.PermissionError):
        raise
    except Exception:
        raise bots.Failure("Ошибка соединения") from None


@post
def start(profile):
    user = m._user()
    if not available() or not isinstance(profile, str) or profile not in simulator.profiles:
        raise frappe.PermissionError
    key = m._key(CHANNEL, [user, profile])
    name = frappe.db.get_value(m.ACCOUNT, {"provider_key": key}, "name", for_update=True)
    doc = m._account(name, True) if name else frappe.new_doc(m.ACCOUNT)
    if doc.verified or (doc.token and doc.cursor == "revoke"):
        raise frappe.ValidationError("Сначала отзовите сессию")
    if doc.retry_at and doc.retry_at > now_datetime():
        raise frappe.ValidationError("Дождитесь окончания ограничения частоты")
    doc.update(dict(title=profile, employee=user, channel=CHANNEL, provider_key=key, cursor="code",
                    checked=now_datetime(), verified=0, enabled=0, error=None, retry_at=None))
    state = dict(profile=profile, attempts=0)
    try:
        state.update(_run(state, "start"))
    except bots.Failure as exc:
        doc.cursor = None
        doc.token = None
        if name:
            remove_encrypted_password(m.ACCOUNT, name, "token")
        return m._failure(doc, exc)
    _save(doc, state)
    return m._public(doc)


@post
def manage(name, action, proof="", peer="", days=""):
    doc = m._account(name, True)
    state = _read(doc)
    if action == "cancel" and doc.cursor in ("code", "password"):
        return _clear(doc)
    if doc.retry_at and doc.retry_at > now_datetime():
        if action == "revoke" and doc.cursor in ("ready", "revoke"):
            doc.enabled = doc.verified = 0
            doc.cursor, doc.error = "revoke", "Повторите отзыв после ограничения частоты"
            m._store(doc)
            return m._public(doc)
        raise frappe.ValidationError("Дождитесь окончания ограничения частоты")
    try:
        if action == "revoke" and doc.cursor in ("ready", "revoke"):
            if _run(state, action):
                return _clear(doc)
            doc.enabled = doc.verified = 0
            doc.cursor = "revoke"
            return m._failure(doc, bots.Failure("Ошибка соединения"))
        if action in ("code", "password") and doc.cursor == action:
            if now_datetime() >= doc.checked + timedelta(minutes=5):
                return _clear(doc, "Время входа истекло")
            if proof not in simulator.proofs[action]:
                raise frappe.ValidationError("Требуется тестовое подтверждение")
            result = _run(state, action, proof=proof)
            if result == "invalid":
                state["attempts"] += 1
                if state["attempts"] >= 3:
                    return _clear(doc, "Начните вход заново")
                doc.error = "Неверное подтверждение"
            elif result == "password":
                doc.cursor, doc.error = "password", None
            else:
                if doc.external_id and doc.external_id != result["identity"]:
                    return _clear(doc, "Аккаунт изменился")
                state = dict(profile=doc.title, **result)
                doc.external_id = result["identity"]
                doc.cursor, doc.error, doc.verified, doc.enabled = "ready", None, 1, 1
            _save(doc, state)
            return m._public(doc)
        if doc.cursor != "ready" or not doc.enabled or not doc.verified:
            raise frappe.PermissionError
        if action == "dialogs":
            return dict(dialogs=_run(state, action))
        if action != "history" or str(days) not in ("1", "7", "30") or not isinstance(peer, str):
            raise frappe.ValidationError("Укажите диалог и период")
        existing = frappe.db.get_value(m.DIALOG, {"account": name, "peer": peer}, "name", for_update=True)
        if existing:
            m._dialog(existing, True)
        events = _run(state, action, peer=peer, days=int(days))
        for event in reversed(events):
            m._apply(doc, event)
        doc.synced, doc.error, doc.retry_at = now_datetime(), None, None
        m._store(doc)
        return dict(m._public(doc), matched=len(events))
    except bots.Failure as exc:
        if exc.revoked:
            return _clear(doc, "Ошибка авторизации")
        if action == "revoke":
            doc.enabled = doc.verified = 0
            doc.cursor = "revoke"
        return m._failure(doc, exc)


def transmit(doc, peer, body, reply):
    state = _read(doc)
    return _run(state, "send", peer=peer, body=body, reply=reply)
